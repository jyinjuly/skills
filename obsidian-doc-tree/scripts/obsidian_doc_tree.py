#!/usr/bin/env python3
"""Scaffold an Obsidian documentation tree from a documentation site URL.

The tool intentionally creates an empty structural skeleton only:
directories, zero-byte leaf notes, zero-byte same-name folder notes, and
custom-sort ``sortspec.md`` notes. It never writes page content or downloads
images, and it never edits the vault's ``.obsidian`` configuration.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional, Sequence

try:
    from lxml import etree, html as lxml_html
except ImportError as exc:  # pragma: no cover - environment guidance
    raise SystemExit(
        "This skill needs lxml. Run it with DSH's bundled Python "
        "(see load_workspace_dependencies), not an arbitrary system Python."
    ) from exc

VERSION = "1.0.0"
SORTSPEC_NAME = "sortspec.md"
OBSIDIAN_DIR = ".obsidian"
MAX_COMPONENT_BYTES = 160

# Characters Windows forbids in a filename (and that Obsidian sync may hit on
# another OS). Full-width equivalents keep the title visually recognisable.
FILENAME_TRANSLATION = str.maketrans({
    "<": "＜", ">": "＞", ":": "：", '"': "＂", "/": "／",
    "\\": "＼", "|": "｜", "?": "？", "*": "＊",
})
WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
CUSTOM_SORT_SENSITIVE_PREFIXES = (
    "<", ">", "/", "//", "\\", "...", "target-folder:", "name:", "regexp:",
    "for-name:", "debug:", "bookmarks:", "with-icon:", "with-metadata:",
    "sorting:", "order-asc:", "order-desc:", "asc:", "desc:", "/!", "/!!",
    "/!!!", "/+", "/%",
)


class SkillError(Exception):
    """Base error with a user-facing explanation."""


class ExtractionError(SkillError):
    pass


class ConflictError(SkillError):
    def __init__(self, conflicts: list[str]):
        self.conflicts = conflicts
        super().__init__(f"{len(conflicts)} existing path conflict(s)")


@dataclass
class NavNode:
    title: str
    href: Optional[str] = None
    children: list["NavNode"] = field(default_factory=list)
    name: str = ""

    @property
    def is_dir(self) -> bool:
        return bool(self.children)


@dataclass
class NavExtraction:
    adapter: str
    selector: str
    tree: list[NavNode]
    nodes: int
    depth: int


@dataclass
class DirPlan:
    rel: str                       # posix path relative to vault, '' for root
    title: str
    entries: list[str] = field(default_factory=list)  # visible children only
    folder_note: Optional[str] = None


@dataclass
class NotePlan:
    rel: str
    title: str
    kind: str                      # 'leaf' or 'folder-note'
    directory: str


@dataclass
class SortPlan:
    directory: str
    rel: str
    expected: str
    entries: list[str]


@dataclass
class Plan:
    dirs: list[DirPlan] = field(default_factory=list)
    notes: list[NotePlan] = field(default_factory=list)
    sorts: list[SortPlan] = field(default_factory=list)
    exempt_dirs: list[str] = field(default_factory=list)
    replacements: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class Preflight:
    create_dirs: list[str] = field(default_factory=list)
    existing_dirs: int = 0
    create_notes: list[NotePlan] = field(default_factory=list)
    existing_empty_notes: int = 0
    create_sorts: list[SortPlan] = field(default_factory=list)
    replace_sorts: list[SortPlan] = field(default_factory=list)
    existing_sorts: int = 0
    conflicts: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Fetch and navigation extraction
# ---------------------------------------------------------------------------
def fetch_html(url: str, timeout: float = 60.0, max_bytes: int = 25_000_000, retries: int = 3) -> tuple[bytes, str]:
    """Fetch one HTML page; return (body, final URL after redirects)."""
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ExtractionError("URL must be an http:// or https:// address")
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; ObsidianDocTree/1.0; structural scaffold)",
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1",
            "Accept-Encoding": "identity",
        },
    )
    last_error = ""
    response_data = None
    for attempt in range(1, max(1, retries) + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read(max_bytes + 1)
                final_url = response.geturl()
                encoding = (response.headers.get("Content-Encoding") or "").lower()
                status = getattr(response, "status", 200)
                response_data = (body, final_url, encoding, status)
                break
        except urllib.error.HTTPError as exc:
            last_error = f"HTTP {exc.code} while fetching {url}"
            if exc.code not in (429, 500, 502, 503, 504):
                raise ExtractionError(last_error) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = f"Could not fetch {url}: {exc}"
        if attempt < retries:
            time.sleep(min(1.5 * attempt, 5.0))
    if response_data is None:
        raise ExtractionError(last_error or f"Could not fetch {url}")
    body, final_url, encoding, status = response_data
    if status != 200:
        raise ExtractionError(f"HTTP {status} while fetching {url}")
    if len(body) > max_bytes:
        raise ExtractionError(f"HTML response exceeds the {max_bytes}-byte safety limit")
    if encoding == "gzip":
        try:
            body = gzip.decompress(body)
        except OSError as exc:
            raise ExtractionError("Server returned invalid gzip content") from exc
    if not body.strip():
        raise ExtractionError("Server returned an empty HTML document")
    return body, final_url


def _clean_title(text: str) -> str:
    text = (text or "").replace("\u00a0", " ").replace("\u200b", "").replace("\ufeff", "")
    return re.sub(r"\s+", " ", text).strip()


def _is_elem(node) -> bool:
    return isinstance(getattr(node, "tag", None), str)


def _class_list(el) -> list[str]:
    return (el.get("class") or "").split()


def _has_class(el, wanted: str) -> bool:
    return wanted in _class_list(el)


def _node_title(el, fallback: str = "") -> str:
    title = _clean_title(el.text_content())
    if title:
        return title
    for attr in ("aria-label", "title"):
        value = _clean_title(el.get(attr) or "")
        if value:
            return value
    return _clean_title(fallback)


def _parse_antora_list(ul) -> list[NavNode]:
    result: list[NavNode] = []
    for li in ul:
        if not _is_elem(li) or li.tag != "li" or not _has_class(li, "nav-item"):
            continue
        anchor = next((c for c in li if _is_elem(c) and c.tag == "a" and _has_class(c, "nav-link")), None)
        label = next((c for c in li if _is_elem(c) and c.tag == "span" and _has_class(c, "nav-text")), None)
        sub = next((c for c in li if _is_elem(c) and c.tag == "ul" and _has_class(c, "nav-list")), None)
        children = _parse_antora_list(sub) if sub is not None else []
        if anchor is None and label is None:
            # Antora can wrap the real depth-0 list inside an unlabeled li.
            result.extend(children)
            continue
        source = anchor if anchor is not None else label
        title = _node_title(source)
        if not title:
            continue
        href = anchor.get("href") if anchor is not None else None
        href = href.strip() if isinstance(href, str) else None
        if href == "":
            href = None
        result.append(NavNode(title=title, href=href, children=children))
    return result


def extract_antora(doc) -> Optional[NavExtraction]:
    best: Optional[NavExtraction] = None
    navs = [n for n in doc.xpath("//nav") if _is_elem(n) and _has_class(n, "nav-menu")]
    for index, nav in enumerate(navs):
        uls = [c for c in nav if _is_elem(c) and c.tag == "ul" and _has_class(c, "nav-list")]
        for ul in uls:
            tree = _parse_antora_list(ul)
            if not tree:
                continue
            nodes, depth = _tree_stats(tree)
            candidate = NavExtraction("antora", f"nav.nav-menu#{index + 1} > ul.nav-list", tree, nodes, depth)
            if best is None or candidate.nodes > best.nodes:
                best = candidate
    return best


def _tree_stats(nodes: Sequence[NavNode]) -> tuple[int, int]:
    count = 0
    depth = 0
    for n in nodes:
        sub_count, sub_depth = _tree_stats(n.children)
        count += 1 + sub_count
        depth = max(depth, 1 + sub_depth)
    return count, depth


def _iter_before_nested_lists(li) -> Iterable:
    """Yield descendants of an li except the contents of nested lists."""
    for child in li:
        if not _is_elem(child):
            continue
        if child.tag in ("ul", "ol"):
            continue
        yield child
        yield from _iter_before_nested_lists(child)


def _parse_generic_list(list_el) -> list[NavNode]:
    result: list[NavNode] = []
    for li in list_el:
        if not _is_elem(li) or li.tag != "li":
            continue
        own = list(_iter_before_nested_lists(li))
        anchors = [e for e in own if e.tag == "a" and e.get("href") is not None]
        label_el = next((a for a in anchors if _node_title(a)), None)
        if label_el is None:
            label_el = next((e for e in own if e.tag in ("span", "label", "button", "h1", "h2", "h3", "h4", "h5", "h6", "strong", "p") and _node_title(e)), None)
        title = _node_title(label_el) if label_el is not None else _clean_title(li.text or "")
        href = None
        if label_el is not None and label_el.tag == "a":
            href = (label_el.get("href") or "").strip() or None
        elif anchors:
            # Label came from a non-anchor element; still retain an adjacent link.
            first_anchor = next((a for a in anchors if (a.get("href") or "").strip()), None)
            if first_anchor is not None and not title:
                title = _node_title(first_anchor)
            if first_anchor is not None and label_el is not None and title == _node_title(label_el):
                href = (first_anchor.get("href") or "").strip() or None
        # Lists whose nearest li ancestor is this li are its direct children.
        child_lists: list = []
        for nested in li.iter("ul", "ol"):
            parent = nested.getparent()
            while parent is not None and parent is not li and parent.tag != "li":
                parent = parent.getparent()
            if parent is li:
                child_lists.append(nested)
        children: list[NavNode] = []
        for nested in child_lists:
            children.extend(_parse_generic_list(nested))
        if not title:
            result.extend(children)
            continue
        result.append(NavNode(title=title, href=href, children=children))
    return result


def _generic_container_score(el, tree: list[NavNode], base_url: str) -> tuple[int, str]:
    hints = " ".join(
        str(el.get(attr) or "") for attr in ("class", "id", "aria-label", "role")
    ).lower()
    if not hints:
        hints = el.tag.lower()
    bad = re.search(r"breadcrumb|pagination|pager|navbar|topbar|footer|social|language|version|outline|related|search", hints)
    good = re.search(r"sidebar|side-bar|side-nav|sidenav|nav-menu|navmenu|menu|toc|tree|navigation|docs-nav|catalog|book", hints)
    _, depth = _tree_stats(tree)

    def link_count(nodes):
        return sum((1 if (not n.children and n.href) else 0) + link_count(n.children) for n in nodes)

    def internal_count(nodes):
        return sum((1 if (not n.children and n.href and _is_same_site_url(base_url, n.href)) else 0) + internal_count(n.children) for n in nodes)

    internals = internal_count(tree)
    links = link_count(tree)
    score = internals * 10 + links * 3 + depth * 8 + (50 if good else 0) - (500 if bad else 0)
    return score, hints[:120]


def extract_generic(doc, base_url: str, nav_xpath: Optional[str] = None) -> NavExtraction:
    candidates: list[tuple[int, NavExtraction, str]] = []
    if nav_xpath:
        try:
            roots = doc.xpath(nav_xpath)
        except Exception as exc:
            raise ExtractionError(f"Invalid --nav-xpath: {exc}") from exc
        roots = [r for r in roots if _is_elem(r)]
        if not roots:
            raise ExtractionError("--nav-xpath matched no elements in the fetched HTML")
        trees: list[NavNode] = []
        for root in roots:
            if root.tag in ("ul", "ol"):
                trees.extend(_parse_generic_list(root))
            else:
                for lst in root.iter("ul", "ol"):
                    # Use only list roots: no li ancestor inside this root.
                    parent = lst.getparent()
                    nested = False
                    while parent is not None and parent is not root:
                        if parent.tag == "li":
                            nested = True
                            break
                        parent = parent.getparent()
                    if not nested:
                        trees.extend(_parse_generic_list(lst))
        if not trees:
            raise ExtractionError("The elements matched by --nav-xpath contain no usable nested list")
        nodes, depth = _tree_stats(trees)
        return NavExtraction("generic-list", f"xpath:{nav_xpath}", trees, nodes, depth)

    for el in doc.xpath("//nav | //aside | //*[(@role='navigation' or @role='tree' or @role='menu')]"):
        if not _is_elem(el):
            continue
        hints = " ".join(str(el.get(a) or "") for a in ("class", "id", "aria-label", "role")).lower()
        if not hints:
            continue
        trees: list[NavNode] = []
        for lst in el.iter("ul", "ol"):
            parent = lst.getparent()
            has_li_ancestor = False
            while parent is not None and parent is not el:
                if parent.tag == "li":
                    has_li_ancestor = True
                    break
                parent = parent.getparent()
            if not has_li_ancestor:
                trees.extend(_parse_generic_list(lst))
        if not trees:
            continue
        score, hint = _generic_container_score(el, trees, base_url)
        nodes, depth = _tree_stats(trees)
        if nodes < 2:
            continue
        ident = el.get("id") or ""
        selector = f"{el.tag}" + (f"#{ident}" if ident else "") + f" [{hint}]"
        candidates.append((score, NavExtraction("generic-list", selector, trees, nodes, depth), hint))
    if not candidates:
        raise ExtractionError(
            "No recognised navigation tree was found. Antora nav.nav-menu was not present, and no "
            "navigation/aside container with nested lists was detected. The site may build its menu "
            "with JavaScript or expose it under different markup. This skill does not execute JS. "
            "Inspect the fetched HTML and, for a simple nested <ul>/<ol> tree, pass --nav-xpath."
        )
    candidates.sort(key=lambda item: item[0], reverse=True)
    best = candidates[0][1]
    # Attach the choice as a low-noise note for the caller.
    best.selector += f" (score {candidates[0][0]})"
    return best


def _prune_tree(nodes: list[NavNode]) -> tuple[list[NavNode], list[str]]:
    kept: list[NavNode] = []
    dropped: list[str] = []
    for node in nodes:
        node.title = _clean_title(node.title)
        if not node.title:
            continue
        children, sub_dropped = _prune_tree(node.children)
        dropped.extend(sub_dropped)
        if children:
            node.children = children
            kept.append(node)
        elif node.href and node.href.strip() not in ("", "#"):
            node.children = []
            kept.append(node)
        else:
            dropped.append(node.title)
    return kept, dropped


def extract_navigation(doc, base_url: str, adapter: str = "auto", nav_xpath: Optional[str] = None) -> tuple[NavExtraction, list[str]]:
    warnings: list[str] = []
    if nav_xpath and adapter == "auto":
        adapter = "generic-list"
    extraction: Optional[NavExtraction] = None
    if adapter in ("auto", "antora"):
        extraction = extract_antora(doc)
        if extraction is None and adapter == "antora":
            raise ExtractionError("Antora navigation not found (expected nav.nav-menu > ul.nav-list)")
    if extraction is None:
        extraction = extract_generic(doc, base_url, nav_xpath)
    if extraction is None:
        raise ExtractionError("No usable navigation tree found")
    pruned, dropped = _prune_tree(extraction.tree)
    if dropped:
        warnings.append(f"Ignored {len(dropped)} childless navigation entries without a link (e.g. text captions).")
    if not pruned:
        raise ExtractionError("Navigation was found but contained no usable linked entries")
    extraction.tree = pruned
    extraction.nodes, extraction.depth = _tree_stats(pruned)
    if adapter == "auto" and not nav_xpath and extraction.adapter == "generic-list":
        warnings.append("Used the generic HTML-list adapter; validate the extracted tree against the website before relying on it.")
    return extraction, warnings


# ---------------------------------------------------------------------------
# Naming, planning and custom-sort formatting
# ---------------------------------------------------------------------------
def _trim_utf8(text: str, limit: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= limit:
        return text
    cut = encoded[:limit]
    while cut:
        try:
            return cut.decode("utf-8")
        except UnicodeDecodeError:
            cut = cut[:-1]
    return ""


def safe_component(title: str) -> str:
    """Return a deterministic, cross-platform filename component for a title."""
    name = _clean_title(title).translate(FILENAME_TRANSLATION)
    name = "".join(" " if ord(ch) < 32 or ord(ch) == 127 else ch for ch in name).strip().rstrip(". ")
    if not name:
        name = "Untitled"
    if name.split(".", 1)[0].upper() in WINDOWS_RESERVED:
        name = "_" + name
    if len(name.encode("utf-8")) > MAX_COMPONENT_BYTES:
        digest = hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]
        stem = _trim_utf8(name, MAX_COMPONENT_BYTES - 10).rstrip(" .")
        name = f"{stem}-{digest}"
    return name


def _assign_sibling_names(nodes: Sequence[NavNode]) -> None:
    used: set[str] = set()
    for node in nodes:
        base = safe_component(node.title)
        candidate = base
        serial = 2
        while candidate.casefold() in used:
            candidate = f"{base} ({serial})"
            serial += 1
        used.add(candidate.casefold())
        node.name = candidate


def _join_rel(parent: str, name: str) -> str:
    return f"{parent}/{name}" if parent else name


def _is_same_site_url(base_url: str, href: str) -> bool:
    href = (href or "").strip()
    if not href or href.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
        return False
    resolved = urllib.parse.urlsplit(urllib.parse.urljoin(base_url, href))
    base = urllib.parse.urlsplit(base_url)
    return resolved.scheme in ("http", "https") and resolved.netloc.lower() == base.netloc.lower()


def sortspec_text(entries: Sequence[str]) -> str:
    if len(entries) < 2:
        raise ValueError("sortspec is only generated for at least two visible children")
    # Literal block scalar, two-space content indent, LF endings, no self-entry.
    lines = ["---", "sorting-spec: |-"]
    lines.extend("  " + entry for entry in entries)
    lines.extend(["---", ""])
    return "\n".join(lines)


def _sort_entries_sensitive(entries: Iterable[str]) -> list[str]:
    hits = []
    for entry in entries:
        if "..." in entry or entry.startswith(CUSTOM_SORT_SENSITIVE_PREFIXES):
            hits.append(entry)
    return hits


def build_plan(tree: Sequence[NavNode], base_url: str) -> Plan:
    plan = Plan()
    root = DirPlan(rel="", title="")
    plan.dirs.append(root)
    replacements: set[tuple[str, str]] = set()

    def walk(nodes: Sequence[NavNode], directory: DirPlan):
        _assign_sibling_names(nodes)
        for node in nodes:
            if node.name != node.title:
                replacements.add((node.title, node.name))
            if node.children:
                rel = _join_rel(directory.rel, node.name)
                child_dir = DirPlan(rel=rel, title=node.title)
                plan.dirs.append(child_dir)
                directory.entries.append(node.name)
                if node.href and _is_same_site_url(base_url, node.href):
                    # A node that is both a page and a container gets an inside-folder,
                    # same-name folder note, matching the Folder notes plugin setup.
                    child_dir.folder_note = node.name + ".md"
                    plan.notes.append(NotePlan(rel=f"{rel}/{node.name}.md", title=node.title,
                                               kind="folder-note", directory=rel))
                walk(node.children, child_dir)
            else:
                rel = _join_rel(directory.rel, node.name + ".md")
                plan.notes.append(NotePlan(rel=rel, title=node.title, kind="leaf",
                                           directory=directory.rel))
                directory.entries.append(node.name)

    walk(tree, root)
    plan.replacements = sorted(replacements)

    for directory in plan.dirs:
        if len(directory.entries) > 1:
            plan.sorts.append(SortPlan(
                directory=directory.rel,
                rel=_join_rel(directory.rel, SORTSPEC_NAME),
                expected=sortspec_text(directory.entries),
                entries=list(directory.entries),
            ))
        else:
            plan.exempt_dirs.append(directory.rel or ".")
    return plan


# ---------------------------------------------------------------------------
# Filesystem preflight, write and validation
# ---------------------------------------------------------------------------
def _read_text_strict(path: Path) -> Optional[str]:
    try:
        return path.read_bytes().decode("utf-8")
    except (UnicodeDecodeError, OSError):
        return None


def preflight(vault: Path, plan: Plan, overwrite_sortspec: bool = False) -> Preflight:
    result = Preflight()
    if not vault.exists() or not vault.is_dir():
        result.conflicts.append(f"Vault directory does not exist: {vault}")
        return result
    if not (vault / OBSIDIAN_DIR).is_dir():
        result.conflicts.append(
            f"Not an Obsidian vault (missing {OBSIDIAN_DIR}/): {vault}. Run from the vault or pass --vault PATH."
        )
        return result
    vault_real = vault.resolve()

    def contained(path: Path) -> bool:
        try:
            path.resolve(strict=False).relative_to(vault_real)
            return True
        except ValueError:
            return False

    planned_dir_rels = {item.rel for item in plan.dirs}
    for d in plan.dirs:
        path = vault / d.rel if d.rel else vault
        if not contained(path):
            result.conflicts.append(f"Planned directory escapes vault: {d.rel}")
            continue
        if path.exists() or path.is_symlink():
            if path.is_symlink() or not path.is_dir():
                result.conflicts.append(f"Expected directory but found non-directory/symlink: {d.rel or '.'}")
            else:
                result.existing_dirs += 1
        else:
            result.create_dirs.append(d.rel or ".")
    for note in plan.notes:
        path = vault / note.rel
        if not contained(path):
            result.conflicts.append(f"Planned note escapes vault: {note.rel}")
            continue
        if path.exists() or path.is_symlink():
            if path.is_symlink() or not path.is_file():
                result.conflicts.append(f"Expected note path but found directory/symlink: {note.rel}")
            elif path.stat().st_size != 0:
                result.conflicts.append(f"Refusing to overwrite non-empty note: {note.rel}")
            else:
                result.existing_empty_notes += 1
        else:
            result.create_notes.append(note)
    planned_specs = {s.rel for s in plan.sorts}
    for sort in plan.sorts:
        path = vault / sort.rel
        if not contained(path):
            result.conflicts.append(f"Planned sortspec escapes vault: {sort.rel}")
            continue
        if path.exists() or path.is_symlink():
            if path.is_symlink() or not path.is_file():
                result.conflicts.append(f"Expected sortspec file but found directory/symlink: {sort.rel}")
                continue
            current = _read_text_strict(path)
            if current == sort.expected:
                result.existing_sorts += 1
            elif overwrite_sortspec:
                result.replace_sorts.append(sort)
            else:
                result.conflicts.append(f"Existing sortspec differs (pass --overwrite-sortspec to regenerate): {sort.rel}")
        else:
            result.create_sorts.append(sort)

    # Warn about existing non-managed visible items in planned directories. They are
    # deliberately never included in generated sorting specs.
    for d in plan.dirs:
        directory = vault / d.rel if d.rel else vault
        if not directory.is_dir():
            continue
        managed = {SORTSPEC_NAME}
        for entry in d.entries:
            # Plan entries omit the .md suffix; directory entries have no suffix.
            managed.add(entry if _join_rel(d.rel, entry) in planned_dir_rels else entry + ".md")
        if d.folder_note:
            managed.add(d.folder_note)
        for child in sorted(directory.iterdir(), key=lambda p: p.name.casefold()):
            if child.name.startswith(".") or child.name in managed:
                continue
            if d.rel == "" and child.name == OBSIDIAN_DIR:
                continue
            result.warnings.append(f"Existing non-managed item left untouched (not listed in sortspec): {_join_rel(d.rel, child.name)}")
    for extra in sorted(p for p in vault.rglob(SORTSPEC_NAME) if OBSIDIAN_DIR not in p.parts):
        rel = extra.relative_to(vault).as_posix()
        if rel not in planned_specs:
            result.warnings.append(f"Existing sortspec not expected for this tree was left untouched: {rel}")
    for entry in sorted({e for s in plan.sorts for e in s.entries if "..." in e or e.startswith(CUSTOM_SORT_SENSITIVE_PREFIXES)}):
        result.warnings.append(f"Filename may be interpreted specially by custom-sort: {entry!r}")
    return result


def apply_plan(vault: Path, plan: Plan, check: Preflight) -> dict[str, int]:
    created = {"directories": 0, "leaf_notes": 0, "folder_notes": 0, "sortspecs": 0}
    # Parents first; the root and already-existing directories are not recreated.
    for rel in sorted(check.create_dirs, key=lambda s: (0 if s == "." else len(Path(s).parts))):
        directory = vault if rel == "." else vault / rel
        directory.mkdir(parents=False, exist_ok=False)
        created["directories"] += 1
    for note in check.create_notes:
        path = vault / note.rel
        with path.open("xb"):
            pass  # Deliberately zero bytes.
        created["leaf_notes" if note.kind == "leaf" else "folder_notes"] += 1
    for sort in check.create_sorts:
        path = vault / sort.rel
        with path.open("x", encoding="utf-8", newline="\n") as fh:
            fh.write(sort.expected)
        created["sortspecs"] += 1
    for sort in check.replace_sorts:
        path = vault / sort.rel
        path.write_text(sort.expected, encoding="utf-8", newline="\n")
        created["sortspecs"] += 1
    return created


def validate_written(vault: Path, plan: Plan) -> list[str]:
    errors: list[str] = []
    for d in plan.dirs:
        path = vault / d.rel if d.rel else vault
        if not path.is_dir():
            errors.append(f"Missing planned directory: {d.rel or '.'}")
    for note in plan.notes:
        path = vault / note.rel
        if not path.is_file():
            errors.append(f"Missing planned note: {note.rel}")
        elif path.stat().st_size != 0:
            errors.append(f"Planned note is not empty: {note.rel} ({path.stat().st_size} bytes)")
    for sort in plan.sorts:
        path = vault / sort.rel
        if not path.is_file():
            errors.append(f"Missing sortspec: {sort.rel}")
        elif _read_text_strict(path) != sort.expected:
            errors.append(f"sortspec content mismatch after write: {sort.rel}")
    return errors


def summarize(url: str, vault: Path, extraction: NavExtraction, plan: Plan, check: Preflight,
              created: Optional[dict[str, int]], warnings: Sequence[str], dry_run: bool) -> dict:
    counts = {
        "tree_nodes": extraction.nodes,
        "directories": len(plan.dirs) - 1,
        "leaf_notes": sum(n.kind == "leaf" for n in plan.notes),
        "folder_notes": sum(n.kind == "folder-note" for n in plan.notes),
        "sortspecs": len(plan.sorts),
        "exempt_dirs": len(plan.exempt_dirs),
    }
    result = {
        "ok": True,
        "version": VERSION,
        "url": url,
        "vault": str(vault),
        "adapter": extraction.adapter,
        "selector": extraction.selector,
        "nav_nodes": extraction.nodes,
        "nav_depth": extraction.depth,
        "dry_run": dry_run,
        "counts": counts,
        "exempt_dirs": plan.exempt_dirs,
        "filename_substitutions": [{"title": a, "name": b} for a, b in plan.replacements],
        "would_create": {
            "directories": len(check.create_dirs),
            "leaf_notes": sum(n.kind == "leaf" for n in check.create_notes),
            "folder_notes": sum(n.kind == "folder-note" for n in check.create_notes),
            "sortspecs": len(check.create_sorts),
        },
        "existing": {
            "directories": check.existing_dirs,
            "empty_notes": check.existing_empty_notes,
            "identical_sortspecs": check.existing_sorts,
        },
        "would_replace_sortspecs": [s.rel for s in check.replace_sorts],
        "warnings": list(warnings) + check.warnings,
    }
    if created is not None:
        result["created"] = created
        result["validation"] = "passed"
    return result


def print_human(result: dict) -> None:
    c = result["counts"]
    print(f"URL: {result['url']}")
    print(f"Vault: {result['vault']}")
    print(f"Navigation: {result['adapter']} | {result['selector']} | {result['nav_nodes']} nodes, max depth {result['nav_depth']}")
    print(f"Tree: {c['directories']} dirs, {c['leaf_notes']} leaf notes, {c['folder_notes']} folder notes, {c['sortspecs']} sortspecs, {c['exempt_dirs']} dirs without sortspec")
    if result["dry_run"]:
        w = result["would_create"]
        print(f"DRY RUN — would create: {w['directories']} dirs, {w['leaf_notes']} leaf notes, {w['folder_notes']} folder notes, {w['sortspecs']} sortspecs")
        if result["would_replace_sortspecs"]:
            print(f"Would regenerate {len(result['would_replace_sortspecs'])} existing sortspec(s).")
    else:
        w = result["created"]
        print(f"Created/updated: {w['directories']} dirs, {w['leaf_notes']} leaf notes, {w['folder_notes']} folder notes, {w['sortspecs']} sortspecs")
        print("Read-back validation: passed; generated notes are zero bytes, sortspecs match the plan.")
    if result["filename_substitutions"]:
        print("Filename-safe substitutions:")
        for item in result["filename_substitutions"][:20]:
            print(f"  {item['title']} -> {item['name']}")
        if len(result["filename_substitutions"]) > 20:
            print(f"  ... and {len(result['filename_substitutions']) - 20} more")
    if result["warnings"]:
        print("Warnings:")
        for item in result["warnings"][:30]:
            print("  - " + item)
        if len(result["warnings"]) > 30:
            print(f"  ... and {len(result['warnings']) - 30} more")


def scaffold_from_html(body: bytes, url: str, vault: Path, adapter: str = "auto", nav_xpath: Optional[str] = None,
                       dry_run: bool = False, overwrite_sortspec: bool = False) -> dict:
    try:
        doc = lxml_html.fromstring(body)
    except (ValueError, TypeError, etree.ParserError, etree.XMLSyntaxError) as exc:
        raise ExtractionError(f"Fetched content could not be parsed as HTML: {exc}") from exc
    extraction, warnings = extract_navigation(doc, url, adapter, nav_xpath)
    plan = build_plan(extraction.tree, url)
    check = preflight(vault, plan, overwrite_sortspec=overwrite_sortspec)
    if check.conflicts:
        raise ConflictError(check.conflicts)
    created = None if dry_run else apply_plan(vault, plan, check)
    if created is not None:
        errors = validate_written(vault, plan)
        if errors:
            raise SkillError("Read-back validation failed:\n  " + "\n  ".join(errors))
    return summarize(url, vault, extraction, plan, check, created, warnings, dry_run)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="obsidian-doc-tree",
        description=("Create an Obsidian documentation tree skeleton from ONE navigation URL: "
                     "directories, zero-byte notes/folder notes, and custom-sort sortspec.md files."),
    )
    parser.add_argument("url", help="Start URL of the documentation or its navigation page")
    parser.add_argument("--vault", default=".", help="Obsidian vault directory (default: current directory)")
    parser.add_argument("--adapter", choices=("auto", "antora", "generic-list"), default="auto",
                        help="Navigation extractor (default: auto: Antora first, then generic nested HTML lists)")
    parser.add_argument("--nav-xpath", default=None,
                        help="Optional XPath to the navigation container (implies generic-list for auto); use if auto-detection is wrong")
    parser.add_argument("--dry-run", action="store_true", help="Plan and validate conflicts without writing anything")
    parser.add_argument("--overwrite-sortspec", action="store_true",
                        help="Regenerate existing sortspec.md files that differ; non-empty documents are never overwritten")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    parser.add_argument("--timeout", type=float, default=60.0, help="HTTP timeout in seconds (default: 60)")
    parser.add_argument("--retries", type=int, default=3, help="Attempts for transient HTTP/network errors (default: 3)")
    parser.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    vault = Path(args.vault).expanduser().resolve()
    try:
        body, final_url = fetch_html(args.url, timeout=args.timeout, retries=args.retries)
        result = scaffold_from_html(body, final_url, vault, args.adapter, args.nav_xpath,
                                    args.dry_run, args.overwrite_sortspec)
    except ConflictError as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": "conflict", "conflicts": exc.conflicts}, ensure_ascii=False, indent=2))
        else:
            print(f"CONFLICT: nothing was written. {len(exc.conflicts)} problem(s):", file=sys.stderr)
            for item in exc.conflicts[:50]:
                print("  - " + item, file=sys.stderr)
            if len(exc.conflicts) > 50:
                print(f"  ... and {len(exc.conflicts) - 50} more", file=sys.stderr)
        return 2
    except SkillError as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print("ERROR: " + str(exc), file=sys.stderr)
        return 1
    except PermissionError as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": "permission: " + str(exc)}, ensure_ascii=False, indent=2))
        else:
            print("ERROR: permission denied: " + str(exc), file=sys.stderr)
        return 1
    except OSError as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": "filesystem: " + str(exc)}, ensure_ascii=False, indent=2))
        else:
            print("ERROR: filesystem error: " + str(exc), file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print_human(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
