"""
backend/app/services/github_mcp_service.py
GitHub MCP client (`@modelcontextprotocol/server-github`) with automatic
unauthenticated retry on bad/expired tokens and REST fallback so GitHub errors
never crash downstream resume generation.
"""

from __future__ import annotations

import asyncio
from functools import lru_cache
import glob
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Optional

import httpx

from app.core.config import get_settings

GITHUB_MCP_TIMEOUT_SECONDS = 12.0


@lru_cache(maxsize=1)
def _resolve_github_mcp_command() -> Optional[tuple[str, list[str]]]:
    """
    Resolve `@modelcontextprotocol/server-github` directly to `node <dist/index.js>`
    when cached to avoid slow `npx -y` wrapper cold starts.
    """
    node_bin = shutil.which("node")
    if node_bin:
        candidates: list[Path] = []
        here = Path(__file__).resolve()
        for parent in here.parents[:5]:
            candidates.append(
                parent / "node_modules" / "@modelcontextprotocol" / "server-github" / "dist" / "index.js"
            )
        cache_roots: list[str] = []
        for env_var in ("npm_config_cache", "NPM_CONFIG_CACHE"):
            if os.environ.get(env_var):
                cache_roots.append(os.environ[env_var])
        try:
            npm_bin = shutil.which("npm.cmd" if sys.platform == "win32" else "npm")
            if npm_bin:
                out = subprocess.check_output(
                    [npm_bin, "config", "get", "cache"], text=True, timeout=5.0
                ).strip()
                if out and out != "undefined":
                    cache_roots.append(out)
        except Exception:
            pass
        if os.environ.get("LOCALAPPDATA"):
            cache_roots.append(os.path.join(os.environ["LOCALAPPDATA"], "npm-cache"))
        cache_roots.append(os.path.expanduser("~/.npm"))

        for root in dict.fromkeys(cache_roots):
            pattern = os.path.join(
                root, "_npx", "*", "node_modules", "@modelcontextprotocol", "server-github", "dist", "index.js"
            )
            for match in glob.glob(pattern):
                candidates.append(Path(match))

        for entry in candidates:
            if entry.is_file():
                return node_bin, [str(entry)]

    npx_cmd = "npx.cmd" if sys.platform == "win32" else "npx"
    if shutil.which(npx_cmd) is not None:
        return npx_cmd, ["-y", "@modelcontextprotocol/server-github"]
    return None


def _clean_github_env(token: Optional[str]) -> dict[str, str]:
    env = os.environ.copy()
    if token:
        env["GITHUB_PERSONAL_ACCESS_TOKEN"] = token
    else:
        env.pop("GITHUB_PERSONAL_ACCESS_TOKEN", None)
        env.pop("GITHUB_TOKEN", None)
    return env


def _normalize_repo_item(repo: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": repo.get("name", ""),
        "description": repo.get("description") or "",
        "language": repo.get("language") or "",
        "topics": repo.get("topics") or [],
        "stargazers_count": repo.get("stargazers_count", 0),
        "html_url": repo.get("html_url", ""),
        "fork": bool(repo.get("fork", False)),
    }


async def _call_github_mcp_search(
    username: str,
    *,
    token: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Invoke `@modelcontextprotocol/server-github` `search_repositories` for `user:<username>`."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    resolved = _resolve_github_mcp_command()
    if resolved is None:
        command = "npx.cmd" if sys.platform == "win32" else "npx"
        raise FileNotFoundError(f"{command} is not installed on this server")
    command, args = resolved
    server_params = StdioServerParameters(
        command=command,
        args=args,
        env=_clean_github_env(token),
    )

    async def _run() -> list[dict[str, Any]]:
        async with stdio_client(server_params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(
                    "search_repositories",
                    {"query": f"user:{username}", "perPage": 50},
                )
                raw_text = "\n".join(
                    getattr(item, "text", "") for item in (result.content or [])
                ).strip()
                if getattr(result, "isError", False):
                    raise RuntimeError(raw_text or "GitHub MCP returned tool error.")
                payload = json.loads(raw_text) if raw_text else {}
                items = payload.get("items") if isinstance(payload, dict) else payload
                if not isinstance(items, list):
                    raise RuntimeError("GitHub MCP returned unexpected repository payload.")
                return [_normalize_repo_item(r) for r in items if isinstance(r, dict)]

    return await asyncio.wait_for(_run(), timeout=GITHUB_MCP_TIMEOUT_SECONDS)


def _flatten_exception_text(exc: BaseException) -> str:
    if isinstance(exc, BaseExceptionGroup):
        return " | ".join(_flatten_exception_text(sub) for sub in exc.exceptions)
    return str(exc)


def _is_auth_error(exc: Exception) -> bool:
    msg = _flatten_exception_text(exc).lower()
    return any(marker in msg for marker in ("401", "bad credentials", "unauthorized"))


async def _fetch_via_rest(
    username: str,
    *,
    token: Optional[str],
    client_cls: Any = httpx.AsyncClient,
) -> tuple[list[dict[str, Any]], int, str]:
    headers: dict[str, str] = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        async with client_cls(timeout=15.0, headers=headers) as client:
            resp = await client.get(
                f"https://api.github.com/users/{username}/repos",
                params={"sort": "updated", "per_page": 50, "type": "owner"},
            )
            if resp.status_code == 401 and token:
                # Expired/revoked token: retry unauthenticated for public repos
                return await _fetch_via_rest(username, token=None, client_cls=client_cls)
            if resp.status_code != 200:
                return [], resp.status_code, f"GitHub returned HTTP {resp.status_code}."
            repos = resp.json()
    except httpx.RequestError:
        return [], 0, "Could not reach the GitHub API."
    except ValueError:
        return [], 0, "GitHub returned an invalid repository response."

    if not isinstance(repos, list):
        return [], 0, "GitHub returned an invalid repository response."
    return [_normalize_repo_item(r) for r in repos if isinstance(r, dict)], 200, ""


async def fetch_github_repos(
    github_username: str,
    *,
    use_mcp: bool = True,
    client_cls: Any = httpx.AsyncClient,
) -> tuple[list[dict[str, Any]], str, str, str]:
    """
    Fetch public repositories for `github_username`.
    Prefers GitHub MCP (`@modelcontextprotocol/server-github`) with automatic
    unauthenticated retry on 401 and REST fallback.
    Returns (repos, status, error_message, source).
    Never raises — failing GitHub MCP does not crash the pipeline.
    """
    settings = get_settings()
    token = settings.github_access_token if settings.has_github else None

    if use_mcp and token:
        try:
            repos = await _call_github_mcp_search(github_username, token=token)
            return repos, "completed", "", "github_mcp"
        except Exception as exc:
            try:
                repos = await _call_github_mcp_search(github_username, token=None)
                return repos, "completed", "", "github_mcp"
            except Exception as retry_exc:
                mcp_err = _flatten_exception_text(retry_exc)[:120]
    else:
        mcp_err = ""

    repos, status_code, rest_err = await _fetch_via_rest(
        github_username,
        token=token,
        client_cls=client_cls,
    )
    if status_code == 200:
        return repos, "completed", "", "github_rest"

    diagnostic = rest_err or (f"GitHub MCP unavailable ({mcp_err})." if mcp_err else "GitHub fetch failed.")
    return [], "failed", diagnostic, "none"
