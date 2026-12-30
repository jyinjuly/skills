#!/usr/bin/env python3
"""Rewrite external documentation links to local Obsidian deep links.

Scans a vault for Markdown links whose URL base matches the `source`
frontmatter of a translated note. When the target note has content, the
external link is replaced with a local wikilink:

    [turn](https://example.com/docs/page.html#anchor)
      -> [[Page#Section（Turn）|turn]]

Heading anchors (an ``id`` on a heading, or on a section containing a
heading) map to a heading link. Other DOM ids (figures, tables, admonition
blocks, paragraphs, lists, code blocks, ...) map to an Obsidian block:

    [diagram](https://example.com/docs/page.html#architecture)
      -> [[Page#^architecture|diagram]]

For a block anchor the matching block in the note is located by its
English text (or figure caption), and ``^architecture`` is inserted at
the end of the primary (Chinese) block. Existing block ids with the same
name are reused, so hand-written ``^id`` markers also work as an explicit
override when the source page has changed.

The mapping needs no hard-coded domain: any http(s) URL is considered,
and only URLs that match a note's `source` are rewritten. This makes the
script usable for any static documentation site.

Table cells escape the alias separator (``\\|``) because an unescaped
``|`` inside a table would split the cell.

Existing heading links in table cells are also upgraded when they are missing
an alias. Obsidian otherwise renders them as ``Page > Heading`` (or exposes
the whole bilingual heading), which makes compact tables hard to read:

    [[Page#标题（Heading）]]
      -> [[Page#标题（Heading）\\|标题]]

For bilingual headings, the alias uses the Chinese part on the Chinese main
side and the part inside the full-width parentheses in an English original
fold. Plain note links and block-anchor links are left alone.
"""

from __future__ import annotations

import argparse
import hashlib
import html as html_lib
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

try:  # lxml is part of the DSH bundled Python; fall back to headings only.
    from lxml import html as lxml_html
except Exception:  # pragma: no cover - depends on the environment
    lxml_html = None

EXCLUDE_DIRS = {".obsidian", ".trash", ".dsh", ".git", "node_modules", "assets"}
FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.S)
SOURCE_RE = re.compile(r"(?m)^source:\s*(.+?)\s*$")
LINK_MODE_RE = re.compile(r"(?m)^link_mode:\s*(\S+)\s*$")
LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
WIKILINK_RE = re.compile(r"(?<!\\)(!?)\[\[([^\[\]\n]+?)\]\]")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
BILINGUAL_HEADING_RE = re.compile(r"^(.+?)（([^（）]+)）$")
LIST_ITEM_RE = re.compile(r"^\s*(?:[-+*]|\d+[.)])\s+")
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
TRAILING_BLOCK_ID_RE = re.compile(r"(?:^|\s)\^([A-Za-z0-9-]+)\s*$")
STANDALONE_BLOCK_ID_RE = re.compile(r"^\s*\^([A-Za-z0-9-]+)\s*$")
ENGLISH_FOLD_RE = re.compile(r"^\s*>\s*\[!quote\][+-]?\s*英文原文")
TOKEN_RE = re.compile(r"\w+", re.UNICODE)
HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
SIGNATURE_LIMIT = 400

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


def relative_label(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


# ---------------------------------------------------------------------------
# Source page parsing
# ---------------------------------------------------------------------------


def clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def tokenize(value: str) -> list[str]:
    return TOKEN_RE.findall(clean_text(value).casefold())


def tag_of(element: object) -> str:
    tag = getattr(element, "tag", "")
    return tag.lower() if isinstance(tag, str) else ""


def classes_of(element: object) -> list[str]:
    get = getattr(element, "get", None)
    if get is None:
        return []
    return (get("class") or "").split()


def has_class(element: object, name: str) -> bool:
    return name in classes_of(element)


def element_text(element: object) -> str:
    """Text of an element with separators at inline/block tag boundaries.

    ``text_content()`` concatenates adjacent nodes, so ``<li>First</li>
    <li>Second</li>`` would become ``FirstSecond``. Joining the individual
    text chunks keeps the words separate before tokenization.
    """
    return " ".join(part for part in element.itertext() if part and part.strip())


def heading_info(title: str) -> dict[str, object] | None:
    title = clean_text(title)
    if not title:
        return None
    return {"kind": "heading", "title": title}


def token_info(kind: str, text: str) -> dict[str, object] | None:
    tokens = tokenize(text)
    if not tokens:
        return None
    return {"kind": "block", "block_kind": kind, "tokens": tokens[:SIGNATURE_LIMIT]}


def figure_title_tokens(container: object) -> list[list[str]]:
    texts: list[str] = []

    def add(value: str | None) -> None:
        value = clean_text(value or "")
        if value:
            texts.append(value)
            stripped = re.sub(
                r"^(?:figure|table)\s+\d+\s*[.:)]\s*", "", value, flags=re.I
            )
            if stripped and stripped != value:
                texts.append(clean_text(stripped))

    if tag_of(container) == "img":
        nodes = [container]
    else:
        nodes = list(container.xpath('.//*[local-name()="img"]'))
    for node in nodes:
        for attribute in ("alt", "title", "aria-label"):
            add(node.get(attribute))

    for node in container.xpath(
        './/*[local-name()="title" or local-name()="figcaption"]'
    ):
        add(element_text(node))
    for node in container.xpath(
        './/*[contains(concat(" ", normalize-space(@class), " "), " title ")]'
    ):
        add(element_text(node))
    for attribute in ("aria-label", "title"):
        add(container.get(attribute))

    signatures: list[list[str]] = []
    seen: set[tuple[str, ...]] = set()
    for text in texts:
        tokens = tokenize(text)
        if not tokens:
            continue
        key = tuple(tokens)
        if key in seen:
            continue
        seen.add(key)
        signatures.append(tokens)
    signatures.sort(key=len, reverse=True)
    return signatures


def block_info_from_element(el: object) -> dict[str, object] | None:
    def find_ancestor(predicate):
        current = el
        while current is not None:
            if predicate(current):
                return current
            current = current.getparent()
        return None

    # Admonition / callout: must be checked before its layout <table>.
    admonition = find_ancestor(lambda item: has_class(item, "admonitionblock"))
    if admonition is not None:
        contents = admonition.xpath(
            './/td[contains(concat(" ", normalize-space(@class), " "), " content ")]'
        )
        text = (
            " ".join(element_text(cell) for cell in contents)
            if contents
            else element_text(admonition)
        )
        return token_info("admonition", text)

    # Figures: images, inline SVG diagrams and figure/imageblock wrappers.
    figure = find_ancestor(
        lambda item: tag_of(item) in ("img", "svg", "figure")
        or has_class(item, "imageblock")
        or has_class(item, "figure")
    )
    if figure is not None:
        signatures = figure_title_tokens(figure)
        if signatures:
            return {
                "kind": "block",
                "block_kind": "figure",
                "titles": signatures,
            }

    table = find_ancestor(lambda item: tag_of(item) == "table")
    if table is None:
        wrapper = find_ancestor(lambda item: has_class(item, "tableblock"))
        if wrapper is not None:
            tables = wrapper.xpath(".//table")
            if tables:
                table = tables[0]
    if table is not None:
        rows: list[str] = []
        for row in table.xpath(".//tr"):
            ancestors = row.xpath("ancestor::table[1]")
            if ancestors and ancestors[0] is not table:
                continue
            cells = row.xpath("./th|./td")
            if not cells:
                continue
            rows.append(" ".join(clean_text(element_text(cell)) for cell in cells))
        if rows:
            return token_info("table", " ".join(rows))

    code = find_ancestor(
        lambda item: tag_of(item) == "pre"
        or any(has_class(item, name) for name in ("listingblock", "literalblock", "sourceblock"))
    )
    if code is not None:
        source = code
        if tag_of(code) != "pre":
            pres = code.xpath(".//pre")
            if pres:
                source = pres[0]
        info = token_info("code", element_text(source))
        if info is not None:
            return info

    li = find_ancestor(lambda item: tag_of(item) == "li")
    list_container = find_ancestor(
        lambda item: tag_of(item) in ("ul", "ol", "dl")
        or has_class(item, "ulist")
        or has_class(item, "olist")
        or has_class(item, "dlist")
    )
    if li is not None or list_container is not None:
        source = li if li is not None else list_container
        info = token_info("list", element_text(source))
        if info is not None:
            return info

    container = None
    current = el
    while current is not None:
        if tag_of(current) == "p" or has_class(current, "paragraph"):
            container = current
            break
        current = current.getparent()
    if container is None:
        if tag_of(el) in ("div", "blockquote", "dd", "dt", "section"):
            container = el
        else:
            current = el.getparent()
            while current is not None:
                if tag_of(current) in (
                    "p",
                    "div",
                    "blockquote",
                    "dd",
                    "dt",
                    "section",
                ):
                    container = current
                    break
                current = current.getparent()
    if container is None:
        container = el
    return token_info("paragraph", element_text(container))


def anchor_info_from_tree(tree: object, anchor: str) -> dict[str, object] | None:
    try:
        elements = tree.xpath("//*[@id=$value]", value=anchor)
    except Exception:
        return None
    if not elements:
        return None
    el = elements[0]

    if tag_of(el) in HEADING_TAGS:
        return heading_info(el.text_content())

    # An anchor on an inline element nested inside a heading still means the heading.
    parent = el.getparent()
    while parent is not None:
        if tag_of(parent) in HEADING_TAGS:
            return heading_info(parent.text_content())
        parent = parent.getparent()

    # Asciidoctor sections are usually <section id=...><h2>...</h2></section>,
    # but some renderers put the id on a wrapping div.sectN.
    if tag_of(el) == "section" or (
        tag_of(el) == "div"
        and any(name == "section" or name.startswith("sect") for name in classes_of(el))
    ):
        headings = el.xpath(
            ".//*[self::h1 or self::h2 or self::h3 or self::h4 or self::h5 or self::h6]"
        )
        if headings:
            info = heading_info(headings[0].text_content())
            if info is not None:
                return info

    return block_info_from_element(el)


def section_title(html_text: str, anchor: str) -> str | None:
    """Regex fallback kept for heading anchors when lxml is unavailable."""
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


class AnchorResolver:
    """Fetch and parse source pages once per URL/anchor."""

    def __init__(self, insecure: bool = False) -> None:
        self.insecure = insecure
        self.raw_pages: dict[str, str | None] = {}
        self.dom: dict[str, object | None] = {}
        self.cache: dict[tuple[str, str], dict[str, object] | None] = {}

    def page(self, base: str) -> str | None:
        if base not in self.raw_pages:
            self.raw_pages[base] = fetch_html(base, insecure=self.insecure)
        return self.raw_pages[base]

    def info(self, base: str, anchor: str) -> dict[str, object] | None:
        key = (base, anchor)
        if key in self.cache:
            return self.cache[key]

        page = self.page(base)
        info: dict[str, object] | None = None
        if page is not None:
            tree = None
            if lxml_html is not None:
                if base not in self.dom:
                    try:
                        self.dom[base] = lxml_html.fromstring(page)
                    except Exception:
                        self.dom[base] = None
                tree = self.dom[base]
            if tree is not None:
                try:
                    info = anchor_info_from_tree(tree, anchor)
                except Exception:
                    info = None
            if info is None:
                title = section_title(page, anchor)
                if title:
                    info = {"kind": "heading", "title": title}
        self.cache[key] = info
        return info


# ---------------------------------------------------------------------------
# Note parsing / matching
# ---------------------------------------------------------------------------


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


def safe_block_id(anchor: str) -> str:
    """Turn a URL fragment into a valid Obsidian block id (letters/digits/-)."""
    decoded = urllib.parse.unquote(anchor)
    candidate = re.sub(r"[^A-Za-z0-9-]+", "-", decoded).strip("-")
    candidate = re.sub(r"-{2,}", "-", candidate)
    if not candidate:
        digest = hashlib.sha1(decoded.encode("utf-8")).hexdigest()[:8]
        candidate = f"block-{digest}"
    return candidate


def unfenced_flags(lines: list[str]) -> list[bool]:
    flags: list[bool] = []
    marker: str | None = None
    for line in lines:
        match = FENCE_RE.match(line)
        if match:
            token = match.group(1)
            if marker is None:
                marker = token
                flags.append(False)
                continue
            if token[0] == marker[0] and len(token) >= len(marker):
                marker = None
                flags.append(False)
                continue
        flags.append(marker is None)
    return flags


def find_existing_block_id(body: str, wanted: set[str]) -> str | None:
    """Return a block id on any unquoted, unfenced line, if it matches."""
    lines = body.split("\n")
    flags = unfenced_flags(lines)
    for line, is_open in zip(lines, flags):
        if not is_open:
            continue
        match = TRAILING_BLOCK_ID_RE.search(line)
        if match and match.group(1) in wanted:
            return match.group(1)
    return None


def markdown_plain(line: str) -> str:
    """Reduce one Markdown line to searchable plain text (tokens are kept)."""
    code_spans: list[str] = []

    def protect(match: re.Match[str]) -> str:
        code_spans.append(match.group(1))
        return f"\x00{len(code_spans) - 1}\x00"

    value = re.sub(r"`([^`\n]*)`", protect, line)
    # Images: alt text is translated and asset names are local; drop both.
    value = re.sub(r"!\[[^\]\n]*\]\((?:<[^>\n]*>|[^)\n]*)\)", " ", value)

    def wiki(match: re.Match[str]) -> str:
        inner = match.group(1)
        parts = re.split(r"\\?\|", inner, maxsplit=1)
        if len(parts) == 2:
            return parts[1]
        target = parts[0]
        return target.split("#", 1)[-1]

    value = re.sub(r"\[\[([^\]\n]+?)\]\]", wiki, value)
    value = re.sub(r"\[([^\]\n]+)\]\((?:<[^>\n]*>|[^)\n]*)\)", r"\1", value)
    value = re.sub(r"<br\s*/?>", " ", value, flags=re.I)
    value = html_lib.unescape(value)
    for index, span in enumerate(code_spans):
        value = value.replace(f"\x00{index}\x00", span)
    return value


def note_token_index(body: str) -> tuple[list[str], list[int]]:
    tokens: list[str] = []
    token_lines: list[int] = []
    for line_index, line in enumerate(body.split("\n")):
        for token in TOKEN_RE.findall(markdown_plain(line).casefold()):
            tokens.append(token)
            token_lines.append(line_index)
    return tokens, token_lines


def token_hits(tokens: list[str], needle: list[str]) -> list[int]:
    if not needle or len(needle) > len(tokens):
        return []
    haystack = " " + " ".join(tokens) + " "
    sought = " " + " ".join(needle) + " "
    hits: list[int] = []
    position = 0
    while True:
        position = haystack.find(sought, position)
        if position < 0:
            break
        hits.append(haystack.count(" ", 0, position))
        position += 1
    return hits


def signature_prefix_lengths(length: int) -> list[int]:
    """Try the full signature first, then shorter prefixes if it does not match."""
    raw = [length, 240, 160, 100, 60, 36, 20, 12, 6]
    result: list[int] = []
    for value in raw:
        candidate = min(value, length)
        if candidate >= 1 and candidate not in result:
            result.append(candidate)
    if not result:
        result.append(length)
    return result


def find_signature_hits(tokens: list[str], signature: list[str]) -> list[int]:
    for length in signature_prefix_lengths(len(signature)):
        hits = token_hits(tokens, signature[:length])
        if hits:
            return hits
    return []


def enclosing_fold_start(lines: list[str], line_index: int) -> int | None:
    if not lines[line_index].lstrip().startswith(">"):
        return None
    start = line_index
    while start > 0 and lines[start - 1].lstrip().startswith(">"):
        start -= 1
    if ENGLISH_FOLD_RE.match(lines[start].lstrip()):
        return start
    return None


def last_content_before_fold(lines: list[str], fold_start: int) -> int:
    index = fold_start - 1
    while index >= 0:
        stripped = lines[index].strip()
        if not stripped or STANDALONE_BLOCK_ID_RE.match(lines[index]):
            index -= 1
            continue
        return index
    return -1


def kind_of_block_ending_at(lines: list[str], end: int) -> str:
    raw = lines[end]
    stripped = raw.strip()
    if stripped.startswith("|"):
        return "table"
    if stripped.startswith(">"):
        return "quote"
    if stripped.startswith("```") or stripped.startswith("~~~"):
        return "code"
    if stripped.startswith("!["):
        return "image"
    if HEADING_RE.match(raw):
        return "heading"
    if LIST_ITEM_RE.match(raw):
        return "list"
    # Wrapped continuation of a list item.
    cursor = end
    while (
        cursor >= 0
        and lines[cursor].strip()
        and not lines[cursor].strip().startswith((">", "|"))
    ):
        if LIST_ITEM_RE.match(lines[cursor]):
            return "list"
        cursor -= 1
    return "paragraph"


def fence_block_containing(lines: list[str], index: int) -> tuple[int, int] | None:
    start: int | None = None
    marker: str | None = None
    for current, line in enumerate(lines):
        match = FENCE_RE.match(line)
        if not match:
            continue
        token = match.group(1)
        if start is None:
            start = current
            marker = token
        elif marker is not None and token[0] == marker[0] and len(token) >= len(marker):
            if start <= index <= current:
                return start, current
            start = None
            marker = None
    if start is not None and start <= index:
        return start, len(lines) - 1
    return None


def enclosing_list_marker(lines: list[str], index: int) -> int | None:
    cursor = index
    while cursor >= 0 and lines[cursor].strip():
        if LIST_ITEM_RE.match(lines[cursor]):
            return cursor
        if lines[cursor].lstrip().startswith((">", "|", "#", "```", "~~~")):
            return None
        cursor -= 1
    return None


def list_block_end(lines: list[str], start: int) -> int:
    end = start
    index = start + 1
    while index < len(lines):
        if not lines[index].strip():
            lookahead = index + 1
            while lookahead < len(lines) and not lines[lookahead].strip():
                lookahead += 1
            if lookahead < len(lines) and (
                LIST_ITEM_RE.match(lines[lookahead])
                or lines[lookahead].startswith(("  ", "\t"))
            ):
                index = lookahead
                continue
            break
        if LIST_ITEM_RE.match(lines[index]) or lines[index].startswith(("  ", "\t")):
            end = index
            index += 1
            continue
        break
    return end


def is_block_opening(line: str) -> bool:
    stripped = line.lstrip()
    return (
        stripped.startswith(("#", "|", ">", "```", "~~~", "!["))
        or bool(LIST_ITEM_RE.match(line))
    )


def block_region_at(lines: list[str], index: int) -> tuple[int, int, str]:
    fence = fence_block_containing(lines, index)
    if fence is not None:
        return fence[0], fence[1], "code"

    raw = lines[index]
    stripped = raw.strip()
    if stripped.startswith(">"):
        start = index
        while start > 0 and lines[start - 1].lstrip().startswith(">"):
            start -= 1
        end = index
        while end + 1 < len(lines) and lines[end + 1].lstrip().startswith(">"):
            end += 1
        return start, end, "quote"
    if stripped.startswith("|"):
        start = index
        while start > 0 and lines[start - 1].lstrip().startswith("|"):
            start -= 1
        end = index
        while end + 1 < len(lines) and lines[end + 1].lstrip().startswith("|"):
            end += 1
        return start, end, "table"

    marker_index = index if LIST_ITEM_RE.match(raw) else enclosing_list_marker(lines, index)
    if marker_index is not None:
        start = marker_index
        while start > 0 and LIST_ITEM_RE.match(lines[start - 1]):
            start -= 1
        end = list_block_end(lines, marker_index)
        return start, end, "list"
    if stripped.startswith("!["):
        return index, index, "image"
    if HEADING_RE.match(raw):
        return index, index, "heading"

    start = index
    while start > 0 and lines[start - 1].strip() and not is_block_opening(lines[start - 1]):
        start -= 1
    end = index
    while end + 1 < len(lines) and lines[end + 1].strip() and not is_block_opening(lines[end + 1]):
        end += 1
    return start, end, "paragraph"


def block_id_for_region(lines: list[str], end: int) -> str | None:
    match = TRAILING_BLOCK_ID_RE.search(lines[end])
    if match:
        return match.group(1)
    index = end + 1
    while index < len(lines) and not lines[index].strip():
        index += 1
    if index < len(lines):
        match = STANDALONE_BLOCK_ID_RE.match(lines[index])
        if match:
            return match.group(1)
    return None


def apply_block_id(body: str, end: int, kind: str, block_id: str) -> str:
    lines = body.split("\n")
    if kind in ("paragraph", "heading", "image"):
        lines[end] = lines[end].rstrip() + f" ^{block_id}"
        return "\n".join(lines)

    rest = lines[end + 1 :]
    while rest and not rest[0].strip():
        rest.pop(0)
    new_lines = lines[: end + 1] + ["", f"^{block_id}", ""] + rest
    return "\n".join(new_lines)


def find_image_line_at_or_above(lines: list[str], index: int) -> int | None:
    if lines[index].lstrip().startswith("!["):
        return index
    cursor = index - 1
    while cursor >= 0:
        stripped = lines[cursor].strip()
        if not stripped:
            cursor -= 1
            continue
        if stripped.startswith("!["):
            return cursor
        return None
    return None


def find_figure_image_line(
    lines: list[str], info: dict[str, object]
) -> tuple[int | None, str | None]:
    tokens, token_lines = note_token_index("\n".join(lines))
    scores: dict[int, int] = {}
    titles = info.get("titles") or []
    for signature in titles:
        if not signature:
            continue
        matched = False
        for length in signature_prefix_lengths(len(signature)):
            hits = token_hits(tokens, signature[:length])
            if not hits:
                continue
            matched = True
            for hit in hits:
                line_index = token_lines[hit]
                image_line = find_image_line_at_or_above(lines, line_index)
                if image_line is not None:
                    scores[image_line] = max(scores.get(image_line, 0), length)
            if matched:
                break

    if not scores:
        return None, "not matched"
    best = max(scores.values())
    best_lines = [line for line, score in scores.items() if score == best]
    if len(best_lines) != 1:
        return None, "ambiguous"
    return best_lines[0], None


def ensure_block_anchor(
    note: dict[str, object],
    anchor: str,
    info: dict[str, object],
    set_note_body: Callable[[dict[str, object], str], None],
) -> tuple[str | None, str | None, bool]:
    """Create (or reuse) the block id the source anchor should point to.

    Returns ``(block_id, failure_reason, added)``.
    """
    body = str(note["body"])
    lines = body.split("\n")
    block_id = safe_block_id(anchor)

    if info.get("block_kind") == "figure":
        image_line, reason = find_figure_image_line(lines, info)
        if image_line is None:
            return None, reason or "not matched", False
        existing = block_id_for_region(lines, image_line)
        if existing:
            return existing, None, False
        new_body = apply_block_id(body, image_line, "image", block_id)
        set_note_body(note, new_body)
        return block_id, None, True

    tokens, token_lines = note_token_index(body)
    signature = info.get("tokens") or []
    hits = find_signature_hits(tokens, signature)
    if not hits:
        return None, "not matched", False

    fold_hits = [
        hit
        for hit in hits
        if enclosing_fold_start(lines, token_lines[hit]) is not None
    ]
    chosen_hits = fold_hits or hits
    regions: set[tuple[int, str]] = set()
    for hit in chosen_hits:
        line_index = token_lines[hit]
        fold_start = enclosing_fold_start(lines, line_index)
        if fold_start is not None:
            end = last_content_before_fold(lines, fold_start)
            if end < 0:
                continue
            kind = kind_of_block_ending_at(lines, end)
        else:
            _, end, kind = block_region_at(lines, line_index)
        regions.add((end, kind))

    if not regions:
        return None, "not matched", False
    if len(regions) != 1:
        return None, "ambiguous", False

    end, kind = next(iter(regions))
    existing = block_id_for_region(lines, end)
    if existing:
        return existing, None, False
    new_body = apply_block_id(body, end, kind, block_id)
    set_note_body(note, new_body)
    return block_id, None, True


# ---------------------------------------------------------------------------
# Link rewriting
# ---------------------------------------------------------------------------


def is_table_line(line: str) -> bool:
    return bool(re.match(r"^\s*(?:>\s*)*\|", line))


def is_image_link(line: str, start: int) -> bool:
    return start > 0 and line[start - 1] == "!"


def mask_inline_code(line: str) -> str:
    """Blank inline code spans while preserving the line length and offsets."""
    chars = list(line)
    index = 0
    length = len(line)
    while index < length:
        if line[index] != "`":
            index += 1
            continue
        end = index
        while end < length and line[end] == "`":
            end += 1
        run_length = end - index
        search = end
        close = -1
        while search < length:
            if line[search] != "`":
                search += 1
                continue
            close_end = search
            while close_end < length and line[close_end] == "`":
                close_end += 1
            if close_end - search == run_length:
                close = close_end
                break
            search = close_end
        if close < 0:
            index = end
        else:
            chars[index:close] = " " * (close - index)
            index = close
    return "".join(chars)


def table_heading_alias(fragment: str, *, english_fold: bool) -> str:
    """Choose a compact display alias for a bilingual heading fragment."""
    match = BILINGUAL_HEADING_RE.match(fragment)
    if match:
        alias = match.group(2) if english_fold else match.group(1)
    else:
        alias = fragment
    # A literal pipe would terminate the alias in a table cell.
    return alias.strip().replace("|", r"\|")


def ensure_table_heading_aliases(
    text: str,
    *,
    label: str,
    changes: list[str],
) -> tuple[str, bool]:
    """Add aliases to existing heading wikilinks inside table rows.

    Only same-line table rows outside fenced code are considered. A link that
    already has any alias (raw ``|`` or table-safe ``\\|``) is left untouched.
    """
    normalized = text.replace("\r\n", "\n")
    lines = normalized.split("\n")
    in_fence = False
    changed = False

    for index, original_line in enumerate(lines):
        stripped = original_line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence or not is_table_line(original_line):
            continue

        masked = mask_inline_code(original_line)
        matches = list(WIKILINK_RE.finditer(masked))
        if not matches:
            continue
        new_line = original_line
        for match in reversed(matches):
            if match.group(1) == "!":
                continue
            inner = original_line[match.start(2) : match.end(2)]
            if "|" in inner:
                continue
            _, separator, fragment = inner.partition("#")
            if not separator or not fragment or fragment.startswith("^"):
                continue

            alias = table_heading_alias(
                fragment,
                english_fold=enclosing_fold_start(lines, index) is not None,
            )
            if not alias:
                continue
            replacement = f"[[{inner}\\|{alias}]]"
            new_line = (
                new_line[: match.start()] + replacement + new_line[match.end() :]
            )
            changed = True
            changes.append(
                f"{label}: {original_line[match.start():match.end()]} -> {replacement}"
            )
        lines[index] = new_line

    result = "\n".join(lines)
    if text.endswith("\n") and not result.endswith("\n"):
        result += "\n"
    if "\r\n" in text:
        result = result.replace("\n", "\r\n")
    return result, changed


def iter_external_links(text: str):
    """Yield non-image, non-footer links outside fenced code blocks."""
    lines = text.replace("\r\n", "\n").split("\n")
    in_fence = False
    for line in lines:
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if stripped.startswith("**来源**"):
            continue
        for match in LINK_RE.finditer(line):
            if is_image_link(line, match.start()):
                continue
            yield match


def prepare_block_anchors(
    files: list[Path],
    texts: dict[Path, str],
    notes: dict[str, dict[str, object]],
    resolver: AnchorResolver,
    *,
    block_changes: list[str],
    block_failures: dict[tuple[Path, str], str],
    block_resolutions: dict[tuple[Path, str], str],
    set_note_body: Callable[[dict[str, object], str], None],
) -> None:
    """First pass: create/reuse block ids needed by non-heading anchors."""
    for path in files:
        text = texts[path]
        if link_mode(text) == "source":
            continue
        for match in iter_external_links(text):
            url = match.group(2)
            base, separator, anchor = url.partition("#")
            note = notes.get(base.rstrip("/"))
            if note is None:
                continue
            body = str(note["body"])
            if not body.strip() or not separator or not anchor:
                continue

            decoded = urllib.parse.unquote(anchor)
            wanted = {decoded, safe_block_id(decoded)}
            if find_existing_block_id(body, wanted):
                continue

            info = resolver.info(base, decoded)
            if info is None or info.get("kind") != "block":
                continue

            block_id, reason, added = ensure_block_anchor(
                note, decoded, info, set_note_body
            )
            if block_id:
                block_resolutions[(Path(note["path"]), decoded)] = block_id
                if added:
                    block_changes.append(
                        f"{note['label']}: added block id ^{block_id} "
                        f"({info.get('block_kind')}) for #{anchor}"
                    )
            else:
                block_failures[(Path(note["path"]), decoded)] = reason or "not matched"


def replace_links(
    text: str,
    notes: dict[str, dict[str, object]],
    resolver: AnchorResolver,
    *,
    label: str,
    changes: list[str],
    warnings: list[str],
    block_failures: dict[tuple[Path, str], str],
    block_resolutions: dict[tuple[Path, str], str],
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

            fragment: str | None = None
            if separator and anchor:
                decoded = urllib.parse.unquote(anchor)
                existing = find_existing_block_id(
                    body, {decoded, safe_block_id(decoded)}
                )
                if existing:
                    fragment = f"^{existing}"
                elif (Path(note["path"]), decoded) in block_resolutions:
                    fragment = f"^{block_resolutions[(Path(note['path']), decoded)]}"
                else:
                    info = resolver.info(base, decoded)
                    if info is None:
                        warnings.append(f"anchor not found: {url}")
                        continue
                    if info.get("kind") == "heading":
                        heading = find_heading(body, str(info.get("title", "")))
                        if not heading:
                            warnings.append(
                                f"heading not matched for '{info.get('title')}' "
                                f"in {note['path']} ({url})"
                            )
                            continue
                        fragment = heading
                    else:
                        reason = block_failures.get((Path(note["path"]), decoded))
                        if reason:
                            warnings.append(
                                f"block anchor {reason}: {url} ({note['path']})"
                            )
                        else:
                            warnings.append(
                                f"block anchor not matched: {url} ({note['path']})"
                            )
                        continue

            name = str(note["name"])
            table = is_table_line(original_line)
            alias_separator = "\\|" if table else "|"
            if fragment is not None:
                replacement = f"[[{name}#{fragment}{alias_separator}{display}]]"
            elif display == name:
                replacement = f"[[{name}]]"
            else:
                replacement = f"[[{name}{alias_separator}{display}]]"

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

    texts: dict[Path, str] = {}
    notes: dict[str, dict[str, object]] = {}
    duplicates: list[str] = []
    for path in files:
        text = read_text(path)
        texts[path] = text
        source = note_source(text)
        if not source:
            continue
        key = source.split("#")[0].rstrip("/")
        if key in notes:
            duplicates.append(f"{path} and {notes[key]['path']} share source {key}")
            continue
        frontmatch = FRONTMATTER_RE.match(text)
        prefix = text[: frontmatch.end()] if frontmatch else ""
        notes[key] = {
            "path": path,
            "name": path.stem,
            "label": relative_label(path, root),
            "prefix": prefix,
            "body": body_of(text),
        }

    name_groups: dict[str, list[Path]] = {}
    for note in notes.values():
        note_path = Path(note["path"])
        name_groups.setdefault(note_path.stem.casefold(), []).append(note_path)
    name_warnings = [
        f"duplicate note name '{paths[0].stem}': "
        + ", ".join(relative_label(path, root) for path in sorted(paths))
        + " (run unique_note_names.py --check --show-links)"
        for paths in name_groups.values()
        if len(paths) > 1
    ]

    link_changes: list[str] = []
    block_changes: list[str] = []
    alias_changes: list[str] = []
    warnings: list[str] = list(duplicates) + name_warnings
    block_failures: dict[tuple[Path, str], str] = {}
    block_resolutions: dict[tuple[Path, str], str] = {}
    modified: set[Path] = set()

    def set_note_body(note: dict[str, object], new_body: str) -> None:
        note["body"] = new_body
        note_path = Path(note["path"])
        texts[note_path] = str(note["prefix"]) + new_body
        modified.add(note_path)

    resolver = AnchorResolver(insecure=args.insecure)
    prepare_block_anchors(
        files,
        texts,
        notes,
        resolver,
        block_changes=block_changes,
        block_failures=block_failures,
        block_resolutions=block_resolutions,
        set_note_body=set_note_body,
    )

    for path in files:
        text = texts[path]
        if link_mode(text) == "source":
            continue
        label = relative_label(path, root)
        updated, changed = replace_links(
            text,
            notes,
            resolver,
            label=label,
            changes=link_changes,
            warnings=warnings,
            block_failures=block_failures,
            block_resolutions=block_resolutions,
        )
        updated, aliases_changed = ensure_table_heading_aliases(
            updated,
            label=label,
            changes=alias_changes,
        )
        if changed or aliases_changed:
            texts[path] = updated
            modified.add(path)

    if not args.dry_run:
        for path in modified:
            with path.open("w", encoding="utf-8", newline="") as handle:
                handle.write(texts[path])

    if not link_changes and not block_changes and not alias_changes:
        print("No links to relink.")
    else:
        for entry in block_changes:
            print(entry)
        for entry in link_changes:
            print(entry)
        for entry in alias_changes:
            print(entry)
        suffix = " (dry run, no write)" if args.dry_run else ""
        if block_changes:
            print(f"Added {len(block_changes)} block id(s).{suffix}")
        if link_changes:
            print(f"Changed {len(link_changes)} link(s).{suffix}")
        if alias_changes:
            print(f"Aliased {len(alias_changes)} table heading link(s).{suffix}")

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
