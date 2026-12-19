#!/usr/bin/env python3
"""Download the content images of a documentation page.

Reads a page, keeps images from the main content (``<main>`` or
``<article>`` when present), resolves relative URLs, and saves them next
to the target note as ``<Note name> NN.<ext>``. Prints the source ->
local mapping and ready-to-paste Markdown image links.

The script is site-agnostic. Use ``--include`` / ``--exclude`` (or the
optional ``config.json``) to restrict which images belong to the body,
e.g. for Spring AI docs: ``--include _images/``.
"""

from __future__ import annotations

import argparse
import html as html_lib
import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ALLOWED_EXTENSIONS = {".png", ".jpg", ".jpeg", ".svg", ".gif", ".webp"}
TAG_RE = re.compile(r"<(img|source)\b[^>]*>", re.I)
MAIN_RE = re.compile(r"<main\b[^>]*>(.*?)</main>", re.I | re.S)
ARTICLE_RE = re.compile(r"<article\b[^>]*>(.*?)</article>", re.I | re.S)
USER_AGENT = "Mozilla/5.0 (compatible; dsh-obsidian-doc-bilingual/1.0)"


def make_ssl_context(insecure: bool) -> ssl.SSLContext:
    if insecure:
        return ssl._create_unverified_context()
    try:
        import certifi  # type: ignore

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def fetch(url: str, insecure: bool = False) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(
        request, timeout=30, context=make_ssl_context(insecure)
    ) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(charset, errors="replace")


def attribute(tag: str, name: str) -> str | None:
    match = re.search(rf'(?<![\w-]){re.escape(name)}\s*=\s*["\']([^"\']*)["\']', tag, re.I)
    if not match:
        return None
    value = html_lib.unescape(match.group(1)).strip()
    return value or None


def first_srcset_url(value: str | None) -> str | None:
    if not value:
        return None
    candidate = value.split(",")[0].strip().split()
    return candidate[0] if candidate else None


def content_html(page: str) -> str:
    for pattern in (MAIN_RE, ARTICLE_RE):
        match = pattern.search(page)
        if match:
            return match.group(1)
    return page


def load_config(path: Path | None) -> dict[str, object]:
    if path is None or not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"cannot read config {path}: {error}", file=sys.stderr)
        return {}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Download content images of a documentation page."
    )
    parser.add_argument("--source-url", required=True, help="page URL")
    parser.add_argument("--target", required=True, help="target note path")
    parser.add_argument(
        "--assets", help="assets directory (default: <target dir>/assets)"
    )
    parser.add_argument(
        "--include",
        action="append",
        default=None,
        help="only keep image URLs containing this substring (repeatable)",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=None,
        help="drop image URLs containing this substring (repeatable)",
    )
    parser.add_argument("--config", help="optional config.json")
    parser.add_argument("--dry-run", action="store_true", help="print mapping only")
    parser.add_argument("--insecure", action="store_true", help="skip TLS checks")
    args = parser.parse_args()

    target = Path(args.target).expanduser().resolve()
    assets = (
        Path(args.assets).expanduser().resolve()
        if args.assets
        else target.parent / "assets"
    )

    config_path = (
        Path(args.config).expanduser().resolve()
        if args.config
        else Path(__file__).resolve().parent.parent / "config.json"
    )
    config = load_config(config_path)
    asset_config = config.get("assets") if isinstance(config.get("assets"), dict) else {}
    includes = [item.lower() for item in (args.include or asset_config.get("include", []))]
    excludes = [item.lower() for item in (args.exclude or asset_config.get("exclude", []))]

    try:
        page = fetch(args.source_url, insecure=args.insecure)
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        print(f"cannot fetch {args.source_url}: {error}", file=sys.stderr)
        return 1

    body = content_html(page)
    entries: list[tuple[str, Path, str]] = []
    seen: set[str] = set()

    for match in TAG_RE.finditer(body):
        tag_name = match.group(1).lower()
        tag = match.group(0)
        if tag_name == "img":
            source = (
                attribute(tag, "src")
                or attribute(tag, "data-src")
                or attribute(tag, "data-original")
                or attribute(tag, "data-lazy-src")
                or first_srcset_url(attribute(tag, "srcset"))
            )
        else:
            source = first_srcset_url(attribute(tag, "srcset"))
        if not source or source.startswith(("data:", "javascript:", "#", "mailto:")):
            continue

        absolute = urllib.parse.urljoin(args.source_url, source)
        lowered = absolute.lower()
        if includes and not any(pattern in lowered for pattern in includes):
            continue
        if any(pattern in lowered for pattern in excludes):
            continue
        if absolute in seen:
            continue

        parsed = urllib.parse.urlsplit(absolute)
        extension = Path(urllib.parse.unquote(parsed.path)).suffix.lower()
        if extension not in ALLOWED_EXTENSIONS:
            continue

        seen.add(absolute)
        index = len(entries) + 1
        filename = f"{target.stem} {index:02d}{extension}"
        entries.append((absolute, assets / filename, filename))

    if not entries:
        print("No content images found.")
        return 0

    errors: list[str] = []
    for absolute, local, filename in entries:
        print(f"{absolute} -> {local}")
        if args.dry_run:
            continue
        if local.exists() and local.stat().st_size > 0:
            print(f"SKIP (exists) {filename}")
            continue
        try:
            assets.mkdir(parents=True, exist_ok=True)
            request = urllib.request.Request(
                absolute, headers={"User-Agent": USER_AGENT}
            )
            with urllib.request.urlopen(
                request, timeout=30, context=make_ssl_context(args.insecure)
            ) as response:
                data = response.read()
            temporary = local.with_suffix(local.suffix + ".part")
            temporary.write_bytes(data)
            temporary.replace(local)
            print(f"SAVED {filename}")
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            errors.append(f"{absolute}: {error}")
            print(f"FAILED {filename}: {error}", file=sys.stderr)

    print()
    for _, local, filename in entries:
        relative = os.path.relpath(local, target.parent).replace("\\", "/")
        print(f"MARKDOWN: ![](<{relative}>)")

    if errors:
        print("--- errors ---", file=sys.stderr)
        for error in errors:
            print(error, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    raise SystemExit(main())
