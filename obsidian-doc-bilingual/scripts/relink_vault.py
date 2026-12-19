#!/usr/bin/env python3
"""Rewrite external documentation links to local Obsidian deep links.

Scans a vault for Markdown links whose URL base matches the `source`
frontmatter of a translated note. When the target note has content, the
external link is replaced with a local wikilink:

    [turn](https://example.com/docs/page.html#anchor)
      -> [[Page#Section（Turn）|turn]]

The mapping needs no hard-coded domain: any http(s) URL is considered,
and only URLs that match a note's `source` are rewritten. This makes the
script usable for any static documentation site.

Table cells use `[[Note#Heading]]` (no alias) because an unescaped `|`
inside a table would split the cell.
"""

from __future__ import annotations

import argparse
import html as html_lib
import re
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path

EXCLUDE_DIRS = {".obsidian", ".trash", ".dsh", ".git", "node_modules", "assets"}
FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.S)
SOURCE_RE = re.compile(r"(?m)^source:\s*(.+?)\s*$")
LINK_MODE_RE = re.compile(r"(?m)^link_mode:\s*(\S+)\s*$")
LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")

USER_AGENT = "Mozilla/5.0 (compatible; dsh-obsidian-doc-bilingual/1.0)"


def make_ssl_context(insecure: bool) -> ssl.SSLContext:
    if insecure:
        return ssl._create_unverified_context()
    try:
        import certifi  # type: ignore

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def fetch_html(url: str, insecure: bool = False) -> str | None:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    context = make_ssl_context(insecure)
    try:
        with urllib.request.urlopen(request, timeout=30, context=context) as response:
            charset = response.headers.get_content_charset() or "utf-8"
            return response.read().decode(charset, errors="replace")
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def frontmatter(text: str) -> str:
    match = FRONTMATTER_RE.match(text)
    return match.group(1) if match else ""


def body_of(text: str) -> str:
    return re.sub(r"\A---\r?\n.*?\r?\n---\r?\n?", "", text, count=1, flags=re.S)


def note_source(text: str) -> str | None:
    match = SOURCE_RE.search(frontmatter(text))
    if not match:
        return None
    return match.group(1).strip().strip('"').strip("'")


def link_mode(text: str) -> str | None:
    match = LINK_MODE_RE.search(frontmatter(text))
    return match.group(1).strip().strip('"').strip("'") if match else None


def find_heading(body: str, title: str) -> str | None:
    """Match a note heading against the source section title.

    Accepts `## Title`, `## 中文（Title）` and `## Title（中文）`.
    """
    wanted = title.casefold()
    for line in body.splitlines():
        match = HEADING_RE.match(line)
        if not match:
            continue
        heading = match.group(2).strip()
        lowered = heading.casefold()
        if lowered == wanted:
            return heading
        if lowered.endswith(f"（{wanted}）") or lowered.endswith(f"({wanted})"):
            return heading
        if lowered.startswith(f"{wanted}（") or lowered.startswith(f"{wanted} ("):
            return heading
    return None


def section_title(html_text: str, anchor: str) -> str | None:
    escaped = re.escape(anchor)
    patterns = [
        rf'<h[1-6][^>]*\sid=["\']{escaped}["\'][^>]*>(.*?)</h[1-6]>',
        rf'<section[^>]*\sid=["\']{escaped}["\'][^>]*>(.*?)</section>',
    ]
    for index, pattern in enumerate(patterns):
        match = re.search(pattern, html_text, re.I | re.S)
        if not match:
            continue
        fragment = match.group(1)
        if index == 1:
            heading = re.search(r"<h[1-6][^>]*>(.*?)</h[1-6]>", fragment, re.I | re.S)
            if not heading:
                continue
            fragment = heading.group(1)
        title = re.sub(r"<[^>]+>", "", fragment)
        title = html_lib.unescape(title)
        title = re.sub(r"\s+", " ", title).strip()
        if title:
            return title
    return None


def is_table_line(line: str) -> bool:
    return bool(re.match(r"^\s*(?:>\s*)?\|", line))


def is_image_link(line: str, start: int) -> bool:
    return start > 0 and line[start - 1] == "!"


def replace_links(
    text: str,
    notes: dict[str, dict[str, object]],
    *,
    insecure: bool,
    label: str,
    changes: list[str],
    warnings: list[str],
    title_cache: dict[str, str | None],
) -> tuple[str, bool]:
    normalized = text.replace("\r\n", "\n")
    lines = normalized.split("\n")
    in_fence = False
    changed = False

    for index, original_line in enumerate(lines):
        stripped = original_line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if stripped.startswith("**来源**"):
            continue

        matches = list(LINK_RE.finditer(original_line))
        if not matches:
            continue

        new_line = original_line
        for match in reversed(matches):
            if is_image_link(original_line, match.start()):
                continue
            display = match.group(1)
            url = match.group(2)
            base, separator, anchor = url.partition("#")
            key = base.rstrip("/")
            note = notes.get(key)
            if note is None:
                continue
            body = str(note["body"])
            if not body.strip():
                continue

            heading: str | None = None
            if separator and anchor:
                cache_key = f"{base}#{anchor}"
                if cache_key not in title_cache:
                    page = fetch_html(base, insecure=insecure)
                    title_cache[cache_key] = section_title(page, anchor) if page else None
                title = title_cache[cache_key]
                if not title:
                    warnings.append(f"anchor not found: {url}")
                    continue
                heading = find_heading(body, title)
                if not heading:
                    warnings.append(
                        f"heading not matched for '{title}' in {note['path']} ({url})"
                    )
                    continue

            name = str(note["name"])
            table = is_table_line(original_line)
            if heading:
                replacement = (
                    f"[[{name}#{heading}]]" if table else f"[[{name}#{heading}|{display}]]"
                )
            elif table or display == name:
                replacement = f"[[{name}]]"
            else:
                replacement = f"[[{name}|{display}]]"

            if replacement == match.group(0):
                continue
            new_line = (
                new_line[: match.start()] + replacement + new_line[match.end() :]
            )
            changed = True
            changes.append(f"{label}: {match.group(0)} -> {replacement}")

        lines[index] = new_line

    result = "\n".join(lines)
    if text.endswith("\n") and not result.endswith("\n"):
        result += "\n"
    if "\r\n" in text:
        result = result.replace("\n", "\r\n")
    return result, changed


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Rewrite external documentation links to local Obsidian deep links."
    )
    parser.add_argument("--vault", default=".", help="vault root (default: current directory)")
    parser.add_argument("--dry-run", action="store_true", help="print changes without writing")
    parser.add_argument("--insecure", action="store_true", help="skip TLS certificate checks")
    args = parser.parse_args()

    root = Path(args.vault).expanduser().resolve()
    if not root.is_dir():
        print(f"vault not found: {root}", file=sys.stderr)
        return 1

    files = sorted(
        path
        for path in root.rglob("*.md")
        if not any(part in EXCLUDE_DIRS for part in path.relative_to(root).parts)
    )

    notes: dict[str, dict[str, object]] = {}
    duplicates: list[str] = []
    for path in files:
        text = read_text(path)
        source = note_source(text)
        if not source:
            continue
        key = source.split("#")[0].rstrip("/")
        if key in notes:
            duplicates.append(f"{path} and {notes[key]['path']} share source {key}")
            continue
        notes[key] = {
            "path": path,
            "name": path.stem,
            "body": body_of(text),
        }

    changes: list[str] = []
    warnings: list[str] = list(duplicates)
    title_cache: dict[str, str | None] = {}

    for path in files:
        text = read_text(path)
        if link_mode(text) == "source":
            continue
        try:
            label = str(path.relative_to(root))
        except ValueError:
            label = str(path)
        updated, changed = replace_links(
            text,
            notes,
            insecure=args.insecure,
            label=label,
            changes=changes,
            warnings=warnings,
            title_cache=title_cache,
        )
        if changed and not args.dry_run:
            with path.open("w", encoding="utf-8", newline="") as handle:
                handle.write(updated)

    if not changes:
        print("No links to relink.")
    else:
        for entry in changes:
            print(entry)
        suffix = " (dry run, no write)" if args.dry_run else ""
        print(f"Changed {len(changes)} link(s).{suffix}")

    if warnings:
        print("--- warnings ---")
        for warning in sorted(set(warnings)):
            print(warning)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    raise SystemExit(main())
