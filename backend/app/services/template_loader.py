"""
backend/app/services/template_loader.py

Ephemeral on-demand LaTeX template loader.
- Reads lightweight metadata strictly from `templates_index.json` (never loads raw `.tex` at startup).
- `use_template(template_id)` downloads ONLY the selected template into an isolated
  `tempfile.TemporaryDirectory()`, yields the directory `Path`, and deletes all downloaded
  `.tex`, `.cls`, `.aux`, `.log`, and intermediate `.pdf` files immediately on exit.
"""

from __future__ import annotations

from html.parser import HTMLParser
import json
import logging
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

import httpx

logger = logging.getLogger(__name__)

TEMPLATES_INDEX_PATH = Path(__file__).resolve().parent.parent / "data" / "templates_index.json"
DOWNLOAD_TIMEOUT_SECONDS = 10.0

_STANDARD_TEXLIVE_CLASSES = {
    "article",
    "scrartcl",
    "extarticle",
    "memoir",
    "report",
    "book",
    "letter",
    "moderncv",
    "res",
    "currvita",
    "europecv",
}

_EXTERNAL_FILE_RE = re.compile(
    r"\\(?:input|include|includegraphics|roundpic|photo|cvpic|bibliography|addbibresource)\s*(?:\[[^\]]*\])?\s*\{([^}]+)\}",
    re.IGNORECASE,
)

_BUILTIN_TEX_INPUTS = {"glyphtounicode", "glyphtounicode.tex"}

_HEX_COLOR_RE = re.compile(
    r"\\definecolor\{[^}]+\}\{HTML\}\{([0-9A-Fa-f]{6})\}",
    re.IGNORECASE,
)


class TemplateDownloadError(Exception):
    """Raised when a template cannot be resolved or downloaded within timeout."""

    def __init__(self, message: str, *, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


_INDEX_CACHE: tuple[str, float, list[dict[str, Any]]] | None = None


def load_templates_index() -> list[dict[str, Any]]:
    """Read lightweight template metadata strictly from `templates_index.json` (zero `.tex` stored)."""
    global _INDEX_CACHE
    if not TEMPLATES_INDEX_PATH.exists():
        return []
    try:
        path_str = str(TEMPLATES_INDEX_PATH)
        mtime = TEMPLATES_INDEX_PATH.stat().st_mtime
        if _INDEX_CACHE is not None and _INDEX_CACHE[0] == path_str and _INDEX_CACHE[1] == mtime:
            return _INDEX_CACHE[2]
        raw = json.loads(TEMPLATES_INDEX_PATH.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            entries = [item for item in raw if isinstance(item, dict)]
            _INDEX_CACHE = (path_str, mtime, entries)
            return entries
    except Exception as exc:
        logger.warning("Failed to read templates_index.json: %s", exc)
    return []


def is_custom_template_key(template_id: str) -> bool:
    """Return True when `template_id` refers to a user-created custom template."""
    return (template_id or "").strip().lower().startswith("custom-")


async def resolve_custom_template_meta(
    template_id: str,
    user_id: Optional[str],
) -> Optional[dict[str, Any]]:
    """Fetch a user's custom template record from MongoDB if available."""
    cleaned = (template_id or "").strip().lower()
    if not cleaned or not user_id or not is_custom_template_key(cleaned):
        return None
    try:
        from app.core.database import get_db

        db = get_db()
        doc = await db.user_templates.find_one(
            {"user_id": user_id, "template_key": cleaned}
        )
        if not doc:
            return None
        doc.pop("_id", None)
        doc["id"] = cleaned
        doc["key"] = cleaned
        doc["source"] = "custom"
        return doc
    except RuntimeError:
        return None


def find_template_meta(template_id: str) -> Optional[dict[str, Any]]:
    """Look up a single template's metadata in `templates_index.json`."""
    cleaned = (template_id or "").strip().lower()
    if not cleaned:
        return None
    for entry in load_templates_index():
        eid = str(entry.get("id") or entry.get("key") or "").strip().lower()
        if eid == cleaned:
            return entry
    return None


def is_self_contained_latex(latex_source: str) -> bool:
    """Return True if LaTeX uses a standard TeX Live documentclass with no external file/image deps."""
    if not latex_source or "\\documentclass" not in latex_source or "\\begin{document}" not in latex_source:
        return False
    cls_match = re.search(r"\\documentclass(?:\[[^\]]*\])?\{([^}]+)\}", latex_source)
    if not cls_match:
        return False
    cls_name = cls_match.group(1).strip().lower()
    if cls_name not in _STANDARD_TEXLIVE_CLASSES:
        return False
    for match in _EXTERNAL_FILE_RE.finditer(latex_source):
        target = match.group(1).strip().lower()
        if match.group(0).lower().startswith("\\input") and target in _BUILTIN_TEX_INPUTS:
            continue
        return False
    return True


def _infer_style_key(meta: dict[str, Any], raw_tex: str = "") -> str:
    haystack = " ".join([
        str(meta.get("name") or meta.get("label") or ""),
        str(meta.get("description") or ""),
        str(meta.get("category") or ""),
        str(meta.get("documentclass") or ""),
        " ".join(str(t) for t in (meta.get("tags") or [])),
        raw_tex[:1200],
    ]).lower()
    if any(tok in haystack for tok in ("academic", "curriculum", "professor", "phd", "research", "harvard", "serif", "publication", "mathptmx")):
        return "classic"
    if any(tok in haystack for tok in ("two-column", "two column", "paracol", "multicol", "sidebar", "altacv", "twentysecond", "hipster", "moderncv")):
        return "compact"
    if any(tok in haystack for tok in ("minimal", "modern", "developer", "software", "tech", "clean")):
        return "modern"
    return "executive"


def _adapt_to_compilable_tex(template_id: str, meta: dict[str, Any], raw_tex: str) -> str:
    """Adapt an Overleaf source with custom .cls / missing \\input into self-contained pdflatex."""
    from app.services.latex_templates import TEMPLATES

    style_key = _infer_style_key(meta, raw_tex)
    base_tex = TEMPLATES[style_key]["template"]
    label = str(meta.get("name") or meta.get("label") or template_id).replace("\n", " ").strip()

    color_match = _HEX_COLOR_RE.search(raw_tex or "")
    if color_match and style_key == "modern":
        hex_code = color_match.group(1).upper()
        base_tex = base_tex.replace(
            r"\definecolor{accent}{HTML}{111111}",
            f"\\definecolor{{accent}}{{HTML}}{{{hex_code}}}",
        )

    header_comment = (
        f"% Adapted for self-contained pdflatex from Overleaf: {label} ({template_id}, style={style_key})\n"
    )
    return header_comment + base_tex.lstrip()


class _OverleafPageParser(HTMLParser):
    """Stdlib HTML parser that extracts `#modalViewSource` code text and `<a>` hrefs without bs4."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._modal_depth = 0
        self._capture_code_depth = 0
        self._pre_chunks: list[str] = []
        self._code_chunks: list[str] = []
        self._in_pre_depth = 0
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if tag_l == "a" and attr_map.get("href"):
            self.hrefs.append(attr_map["href"])

        if self._modal_depth > 0:
            if tag_l == "div":
                self._modal_depth += 1
            elif tag_l == "code":
                self._capture_code_depth += 1
            elif tag_l == "pre":
                self._in_pre_depth += 1
        elif attr_map.get("id") == "modalViewSource":
            self._modal_depth = 1

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if self._modal_depth > 0:
            if tag_l == "code" and self._capture_code_depth > 0:
                self._capture_code_depth -= 1
            elif tag_l == "pre" and self._in_pre_depth > 0:
                self._in_pre_depth -= 1
            elif tag_l == "div":
                self._modal_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._capture_code_depth > 0:
            self._code_chunks.append(data)
        elif self._in_pre_depth > 0:
            self._pre_chunks.append(data)

    @property
    def latex_source(self) -> str:
        if self._code_chunks:
            return "".join(self._code_chunks)
        return "".join(self._pre_chunks)


def _extract_overleaf_tex_and_cls_links(html_text: str, raw_url: str) -> tuple[str, list[tuple[str, str]]]:
    """Extract main.tex from Overleaf `#modalViewSource` (or raw .tex) and optional GitHub .cls raw links."""
    stripped = html_text.lstrip()
    if "\\documentclass" in stripped[:1000] or ("\\begin{document}" in stripped[:4000] and "<html" not in stripped[:500].lower()):
        return html_text, []

    parser = _OverleafPageParser()
    parser.feed(html_text)
    parser.close()
    latex_source = parser.latex_source

    if not latex_source.strip():
        raise TemplateDownloadError(
            f"Template source code not found on {raw_url}.",
            status_code=502,
        )

    cls_match = re.search(r"\\documentclass(?:\[[^\]]*\])?\{([^}]+)\}", latex_source)
    cls_name = cls_match.group(1).strip() if cls_match else ""
    cls_links: list[tuple[str, str]] = []
    if cls_name and cls_name.lower() not in _STANDARD_TEXLIVE_CLASSES:
        for href in parser.hrefs:
            if "github.com/" in href:
                m = re.match(r"https?://github\.com/([^/]+/[^/]+)/?$", href.rstrip("/"))
                if m:
                    repo = m.group(1)
                    cls_links.append(
                        (f"{cls_name}.cls", f"https://raw.githubusercontent.com/{repo}/HEAD/{cls_name}.cls")
                    )
                    break

    return latex_source, cls_links


def _write_temp_template_files(
    temp_dir: Path,
    template_id: str,
    meta: dict[str, Any],
    raw_tex: str,
    cls_assets: dict[str, str],
) -> None:
    (temp_dir / "raw_source.tex").write_text(raw_tex, encoding="utf-8")
    for filename, content in cls_assets.items():
        safe_name = Path(filename).name
        if safe_name and content:
            (temp_dir / safe_name).write_text(content, encoding="utf-8")

    # Ensure temp_dir/main.tex is always self-contained and compilable
    if is_self_contained_latex(raw_tex):
        compilable_tex = raw_tex
    else:
        compilable_tex = _adapt_to_compilable_tex(template_id, meta, raw_tex)
    (temp_dir / "main.tex").write_text(compilable_tex, encoding="utf-8")

    meta_out = {
        "id": template_id,
        "name": meta.get("name") or meta.get("label") or template_id,
        "source": meta.get("source", "overleaf"),
        "source_url": meta.get("source_url", ""),
        "adapted": not is_self_contained_latex(raw_tex),
        "style_key": _infer_style_key(meta, raw_tex),
    }
    (temp_dir / "template_meta.json").write_text(json.dumps(meta_out), encoding="utf-8")


def _download_sync(template_id: str, meta: dict[str, Any], temp_dir: Path) -> None:
    from app.services.latex_templates import TEMPLATES

    source = str(meta.get("source") or "").lower()
    source_url = str(meta.get("source_url") or "").strip()

    t0 = time.perf_counter()
    if source == "custom" and meta.get("latex_source"):
        raw_tex = str(meta["latex_source"])
        _write_temp_template_files(temp_dir, template_id, meta, raw_tex, {})
        logger.info(
            "[TEMPLATE-DOWNLOAD] template_id=%s source=custom bytes=%d temp_dir=%s dt=%.3fs",
            template_id,
            len(raw_tex),
            temp_dir,
            time.perf_counter() - t0,
        )
        return

    if source == "built_in" or source_url.startswith("builtin://"):
        key = str(meta.get("key") or template_id).lower()
        raw_tex = TEMPLATES.get(key, TEMPLATES["executive"])["template"]
        _write_temp_template_files(temp_dir, template_id, meta, raw_tex, {})
        logger.info(
            "[TEMPLATE-DOWNLOAD] template_id=%s source=built_in bytes=%d temp_dir=%s dt=%.3fs",
            template_id,
            len(raw_tex),
            temp_dir,
            time.perf_counter() - t0,
        )
        return

    if not source_url or not source_url.startswith(("http://", "https://")):
        raise TemplateDownloadError(
            f"Template '{template_id}' has an invalid source_url.",
            status_code=400,
        )

    try:
        with httpx.Client(
            timeout=DOWNLOAD_TIMEOUT_SECONDS,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0"},
        ) as client:
            resp = client.get(source_url)
            if resp.status_code >= 400:
                raise TemplateDownloadError(
                    f"Failed to download template '{template_id}' (HTTP {resp.status_code}).",
                    status_code=502,
                )
            raw_tex, cls_links = _extract_overleaf_tex_and_cls_links(resp.text, source_url)
            cls_assets: dict[str, str] = {}
            for cls_name, cls_url in cls_links[:2]:
                try:
                    cls_resp = client.get(cls_url)
                    if cls_resp.is_success and cls_resp.text.strip():
                        cls_assets[cls_name] = cls_resp.text
                except Exception:
                    pass
    except TemplateDownloadError:
        raise
    except httpx.TimeoutException as exc:
        raise TemplateDownloadError(
            f"Downloading template '{template_id}' timed out after {DOWNLOAD_TIMEOUT_SECONDS:.0f}s.",
            status_code=502,
        ) from exc
    except Exception as exc:
        raise TemplateDownloadError(
            f"Failed to download template '{template_id}': {exc}",
            status_code=502,
        ) from exc

    _write_temp_template_files(temp_dir, template_id, meta, raw_tex, cls_assets)
    logger.info(
        "[TEMPLATE-DOWNLOAD] template_id=%s source_url=%s raw_bytes=%d cls_files=%d temp_dir=%s dt=%.3fs",
        template_id,
        source_url,
        len(raw_tex),
        len(cls_assets),
        temp_dir,
        time.perf_counter() - t0,
    )


async def _download_async(template_id: str, meta: dict[str, Any], temp_dir: Path) -> None:
    from app.services.latex_templates import TEMPLATES

    source = str(meta.get("source") or "").lower()
    source_url = str(meta.get("source_url") or "").strip()

    t0 = time.perf_counter()
    if source == "custom" and meta.get("latex_source"):
        raw_tex = str(meta["latex_source"])
        _write_temp_template_files(temp_dir, template_id, meta, raw_tex, {})
        logger.info(
            "[TEMPLATE-DOWNLOAD] template_id=%s source=custom bytes=%d temp_dir=%s dt=%.3fs",
            template_id,
            len(raw_tex),
            temp_dir,
            time.perf_counter() - t0,
        )
        return

    if source == "built_in" or source_url.startswith("builtin://"):
        key = str(meta.get("key") or template_id).lower()
        raw_tex = TEMPLATES.get(key, TEMPLATES["executive"])["template"]
        _write_temp_template_files(temp_dir, template_id, meta, raw_tex, {})
        logger.info(
            "[TEMPLATE-DOWNLOAD] template_id=%s source=built_in bytes=%d temp_dir=%s dt=%.3fs",
            template_id,
            len(raw_tex),
            temp_dir,
            time.perf_counter() - t0,
        )
        return

    if not source_url or not source_url.startswith(("http://", "https://")):
        raise TemplateDownloadError(
            f"Template '{template_id}' has an invalid source_url.",
            status_code=400,
        )

    try:
        async with httpx.AsyncClient(
            timeout=DOWNLOAD_TIMEOUT_SECONDS,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0"},
        ) as client:
            resp = await client.get(source_url)
            if resp.status_code >= 400:
                raise TemplateDownloadError(
                    f"Failed to download template '{template_id}' (HTTP {resp.status_code}).",
                    status_code=502,
                )
            raw_tex, cls_links = _extract_overleaf_tex_and_cls_links(resp.text, source_url)
            cls_assets: dict[str, str] = {}
            for cls_name, cls_url in cls_links[:2]:
                try:
                    cls_resp = await client.get(cls_url)
                    if cls_resp.is_success and cls_resp.text.strip():
                        cls_assets[cls_name] = cls_resp.text
                except Exception:
                    pass
    except TemplateDownloadError:
        raise
    except httpx.TimeoutException as exc:
        raise TemplateDownloadError(
            f"Downloading template '{template_id}' timed out after {DOWNLOAD_TIMEOUT_SECONDS:.0f}s.",
            status_code=502,
        ) from exc
    except Exception as exc:
        raise TemplateDownloadError(
            f"Failed to download template '{template_id}': {exc}",
            status_code=502,
        ) from exc

    _write_temp_template_files(temp_dir, template_id, meta, raw_tex, cls_assets)
    logger.info(
        "[TEMPLATE-DOWNLOAD] template_id=%s source_url=%s raw_bytes=%d cls_files=%d temp_dir=%s dt=%.3fs",
        template_id,
        source_url,
        len(raw_tex),
        len(cls_assets),
        temp_dir,
        time.perf_counter() - t0,
    )


class _EphemeralTemplateContext:
    """Sync and async context manager that downloads a template to an isolated temp dir and deletes it on exit."""

    def __init__(self, template_id: str, override_meta: Optional[dict[str, Any]] = None):
        self.template_id = (template_id or "").strip().lower()
        self._override_meta = override_meta
        self._tmpdir_obj: Optional[tempfile.TemporaryDirectory[str]] = None
        self._temp_path: Optional[Path] = None
        self._entered_at: float = 0.0

    def _prepare(self) -> tuple[dict[str, Any], Path]:
        meta = self._override_meta or find_template_meta(self.template_id)
        if not meta:
            raise TemplateDownloadError(
                f"Template '{self.template_id}' not found in templates_index.json.",
                status_code=400,
            )
        self._entered_at = time.perf_counter()
        self._tmpdir_obj = tempfile.TemporaryDirectory(prefix=f"tpl_{self.template_id[:24]}_")
        self._temp_path = Path(self._tmpdir_obj.name)
        return meta, self._temp_path

    def _cleanup(self) -> None:
        t0 = time.perf_counter()
        path = self._temp_path
        if self._tmpdir_obj is not None:
            try:
                self._tmpdir_obj.cleanup()
            except Exception:
                pass
        if path is not None and path.exists():
            shutil.rmtree(path, ignore_errors=True)
        if path is not None:
            logger.info(
                "[TEMPLATE-DELETED] template_id=%s temp_dir=%s exists=%s cleanup_dt=%.3fs total_dt=%.3fs",
                self.template_id,
                path,
                path.exists(),
                time.perf_counter() - t0,
                time.perf_counter() - self._entered_at if self._entered_at else 0.0,
            )
        self._tmpdir_obj = None
        self._temp_path = None

    def __enter__(self) -> Path:
        meta, path = self._prepare()
        try:
            _download_sync(self.template_id, meta, path)
            return path
        except Exception:
            self._cleanup()
            raise

    def __exit__(self, _exc_type, _exc_val, _exc_tb) -> None:
        self._cleanup()

    async def __aenter__(self) -> Path:
        meta, path = self._prepare()
        try:
            await _download_async(self.template_id, meta, path)
            return path
        except Exception:
            self._cleanup()
            raise

    async def __aexit__(self, _exc_type, _exc_val, _exc_tb) -> None:
        self._cleanup()


def use_template(
    template_id: str,
    override_meta: Optional[dict[str, Any]] = None,
) -> _EphemeralTemplateContext:
    """Create an isolated ephemeral temp directory for `template_id` and delete it on exit."""
    return _EphemeralTemplateContext(template_id, override_meta=override_meta)


def use_user_template(
    template_id: str,
    user_id: Optional[str] = None,
):
    """Async context manager supporting both catalog templates and user custom templates."""
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _ctx():
        cleaned = (template_id or "").strip().lower()
        override_meta = None
        if is_custom_template_key(cleaned):
            override_meta = await resolve_custom_template_meta(cleaned, user_id)
            if not override_meta:
                raise TemplateDownloadError(
                    f"Custom template '{cleaned}' not found.",
                    status_code=404,
                )
        async with use_template(cleaned, override_meta=override_meta) as temp_dir:
            yield temp_dir

    return _ctx()


def read_loaded_template_tex(temp_dir: Path) -> str:
    """Read the compilable `main.tex` inside the ephemeral template directory."""
    main_path = temp_dir / "main.tex"
    if main_path.exists():
        return main_path.read_text(encoding="utf-8")
    return ""


def read_raw_template_tex(temp_dir: Path) -> str:
    """Read the raw downloaded `raw_source.tex` (for source preview) inside `temp_dir`."""
    raw_path = temp_dir / "raw_source.tex"
    if raw_path.exists():
        return raw_path.read_text(encoding="utf-8")
    return read_loaded_template_tex(temp_dir)
