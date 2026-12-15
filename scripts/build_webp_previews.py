#!/usr/bin/env python3
"""
scripts/build_webp_previews.py

Standalone utility to export lightweight WebP resume template thumbnails
(`width <= 600`, `quality = 75`, ~5-7 MB total across 326 templates) into a
gitignored folder for upload to an external CDN (R2, Cloudinary, jsDelivr, etc.),
and optionally rewrite `templates_index.json` `thumbnail_url` fields to point
at `PREVIEW_CDN_BASE_URL`.

Usage:
  python scripts/build_webp_previews.py
  PREVIEW_CDN_BASE_URL="https://cdn.jsdelivr.net/gh/user/resume-previews@main" \
    python scripts/build_webp_previews.py --rewrite-index
"""

from __future__ import annotations

import argparse
import asyncio
import html
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sys

import httpx
from PIL import Image
import pymupdf

REPO_ROOT = Path(__file__).resolve().parents[1]
INDEX_PATH = REPO_ROOT / "backend" / "app" / "data" / "templates_index.json"
FRONTEND_INDEX_PATH = REPO_ROOT / "frontend" / "src" / "data" / "overleafTemplates.json"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "previews-dist"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.overleaf.com/",
    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
}
META_IMAGE_PATTERNS = (
    re.compile(r'<meta[^>]+name=["\']image["\'][^>]+content=["\']([^"\']+)["\']', re.I),
    re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']image["\']', re.I),
)


def encode_webp(img: Image.Image, max_width: int = 600, quality: int = 75) -> bytes:
    """Resize proportionally to `<= max_width` and encode as WebP."""
    if img.mode in ("RGBA", "LA", "P"):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[-1])
        img = bg
    elif img.mode != "RGB":
        img = img.convert("RGB")

    if max_width > 0 and img.width > max_width:
        new_height = max(1, round(img.height * (max_width / img.width)))
        img = img.resize((max_width, new_height), Image.Resampling.LANCZOS)

    buf = BytesIO()
    img.save(buf, format="WEBP", quality=quality, method=6)
    return buf.getvalue()


def render_builtin_webp(entry: dict, max_width: int, quality: int) -> bytes:
    """Render a lightweight WebP preview for a built-in template."""
    key = str(entry.get("key") or entry.get("id") or "executive")
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=612, height=792)
        font = "tiro" if key == "classic" else "helv"
        accent = (0.09, 0.35, 0.56) if key == "modern" else (0.12, 0.14, 0.18)
        page.insert_text((44, 58), "ALEX MORGAN", fontname=font, fontsize=22, color=accent)
        page.insert_text(
            (44, 76),
            "Staff Software Engineer  |  alex@example.com  |  github.com/alexm",
            fontname=font,
            fontsize=9.5,
            color=(0.35, 0.37, 0.42),
        )
        page.draw_line((44, 86), (568, 86), color=accent, width=1.4)
        page.insert_text((44, 114), f"{entry.get('name', key)} ({entry.get('tag', 'ATS')})", fontname=font, fontsize=11, color=accent)
        page.insert_text((44, 134), str(entry.get("description") or "")[:95], fontname=font, fontsize=9, color=(0.25, 0.27, 0.32))
        pix = page.get_pixmap(dpi=120, alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        try:
            return encode_webp(img, max_width=max_width, quality=quality)
        finally:
            img.close()
    finally:
        doc.close()


def extract_meta_image(page_html: str) -> str | None:
    """Extract and HTML-unescape Overleaf `<meta name='image'>` URL."""
    for pattern in META_IMAGE_PATTERNS:
        m = pattern.search(page_html)
        if not m:
            continue
        url = html.unescape(m.group(1)).strip()
        if url and "overleaf_og_logo" not in url.lower():
            return url
    return None


async def build_single_webp(
    client: httpx.AsyncClient,
    entry: dict,
    out_dir: Path,
    max_width: int,
    quality: int,
) -> tuple[str, bool, int]:
    """Download/render one template preview and save `{key}.webp`."""
    key = str(entry.get("key") or entry.get("id") or "").strip().lower()
    out_file = out_dir / f"{key}.webp"
    if not key:
        return key, False, 0

    if entry.get("source") == "built_in":
        data = render_builtin_webp(entry, max_width=max_width, quality=quality)
        out_file.write_bytes(data)
        return key, True, len(data)

    source_url = str(entry.get("source_url") or entry.get("overleaf_url") or "").strip()
    pdf_url = str(entry.get("pdf_url") or "").strip()
    if not pdf_url and source_url.startswith("https://www.overleaf.com/"):
        pdf_url = f"{source_url.rstrip('/')}.pdf"

    # 1. Try Overleaf <meta name="image">
    if source_url.startswith(("https://", "http://")):
        try:
            page_resp = await client.get(source_url)
            if page_resp.is_success:
                img_url = extract_meta_image(page_resp.text)
                if img_url:
                    img_resp = await client.get(img_url)
                    if img_resp.is_success and len(img_resp.content) > 500:
                        with Image.open(BytesIO(img_resp.content)) as im:
                            webp_bytes = encode_webp(im, max_width=max_width, quality=quality)
                        out_file.write_bytes(webp_bytes)
                        return key, True, len(webp_bytes)
        except Exception:
            pass

    # 2. Fallback to PDF page 1 rasterization
    if pdf_url.startswith(("https://", "http://")):
        try:
            pdf_resp = await client.get(pdf_url)
            if pdf_resp.is_success and b"%PDF-" in pdf_resp.content[:1024]:
                doc = pymupdf.open(stream=pdf_resp.content, filetype="pdf")
                try:
                    if doc.page_count >= 1:
                        pix = doc.load_page(0).get_pixmap(dpi=120, alpha=False)
                        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                        try:
                            webp_bytes = encode_webp(img, max_width=max_width, quality=quality)
                        finally:
                            img.close()
                        out_file.write_bytes(webp_bytes)
                        return key, True, len(webp_bytes)
                finally:
                    doc.close()
        except Exception:
            pass

    return key, False, 0


def rewrite_index_thumbnail_urls(cdn_base_url: str, generated_keys: set[str] | None = None) -> None:
    """Point `thumbnail_url` in index JSON files to `{cdn_base_url}/{key}.webp`."""
    base = cdn_base_url.rstrip("/")
    idx_data = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    for entry in idx_data:
        key = str(entry.get("key") or entry.get("id") or "").strip().lower()
        if not key:
            continue
        if generated_keys is None or key in generated_keys:
            entry["thumbnail_url"] = f"{base}/{key}.webp"
    INDEX_PATH.write_text(json.dumps(idx_data, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")

    if FRONTEND_INDEX_PATH.exists():
        fe_data = json.loads(FRONTEND_INDEX_PATH.read_text(encoding="utf-8"))
        for entry in fe_data:
            key = str(entry.get("key") or entry.get("id") or "").strip().lower()
            if not key:
                continue
            if generated_keys is None or key in generated_keys:
                url = f"{base}/{key}.webp"
                entry["thumbnail_url"] = url
                if "preview_image" in entry:
                    entry["preview_image"] = url
        FRONTEND_INDEX_PATH.write_text(json.dumps(fe_data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


async def async_main(args: argparse.Namespace) -> int:
    if not INDEX_PATH.exists():
        print(f"ERROR: Missing {INDEX_PATH}", file=sys.stderr)
        return 1

    entries = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    if args.limit and args.limit > 0:
        entries = entries[: args.limit]

    out_dir = Path(args.output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    sem = asyncio.Semaphore(max(1, args.concurrency))
    generated_keys: set[str] = set()
    total_bytes = 0
    failed: list[str] = []

    async with httpx.AsyncClient(timeout=8.0, follow_redirects=True, headers=HEADERS) as client:
        async def _worker(entry: dict) -> None:
            nonlocal total_bytes
            async with sem:
                key, ok, size = await build_single_webp(
                    client,
                    entry,
                    out_dir,
                    max_width=args.max_width,
                    quality=args.quality,
                )
                if ok:
                    generated_keys.add(key)
                    total_bytes += size
                elif key:
                    failed.append(key)

        await asyncio.gather(*(_worker(item) for item in entries))

    mb = total_bytes / (1024 * 1024)
    print(f"Exported {len(generated_keys)}/{len(entries)} WebP previews to {out_dir} ({mb:.2f} MB total).")
    if failed:
        print(f"Failed ({len(failed)}): {', '.join(failed[:15])}{'...' if len(failed) > 15 else ''}")

    cdn_base = (args.cdn_base_url or "").strip()
    if args.rewrite_index:
        if not cdn_base:
            print("ERROR: --rewrite-index requires --cdn-base-url or PREVIEW_CDN_BASE_URL.", file=sys.stderr)
            return 2
        rewrite_index_thumbnail_urls(cdn_base, generated_keys or None)
        print(f"Rewrote thumbnail_url entries to {cdn_base.rstrip('/')}/<key>.webp")

    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build lightweight WebP template previews for external CDN hosting.")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR), help="Gitignored destination directory for .webp files.")
    parser.add_argument(
        "--cdn-base-url",
        default=os.getenv("PREVIEW_CDN_BASE_URL", ""),
        help="CDN base URL (defaults to PREVIEW_CDN_BASE_URL env var).",
    )
    parser.add_argument("--rewrite-index", action="store_true", help="Rewrite thumbnail_url in templates_index.json to CDN URLs.")
    parser.add_argument("--max-width", type=int, default=600, help="Maximum WebP width in pixels (default: 600).")
    parser.add_argument("--quality", type=int, default=75, help="WebP quality 1-100 (default: 75).")
    parser.add_argument("--concurrency", type=int, default=8, help="Concurrent downloads (default: 8).")
    parser.add_argument("--limit", type=int, default=0, help="Optional limit on number of templates to export.")
    return parser.parse_args()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(async_main(parse_args())))
