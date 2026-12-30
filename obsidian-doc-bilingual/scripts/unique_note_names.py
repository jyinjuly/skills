#!/usr/bin/env python3
"""Keep translated note filenames unique across an Obsidian vault.

Obsidian resolves ``[[Note]]`` by filename. Two notes named ``Chat.md``
in different folders therefore make short wikilinks ambiguous. This
script enforces the vault convention:

    same filename exists -> prefix it with the parent directory name

For a prospective target, ``--target`` reserves a unique path. If a
single existing translated note has the same filename, that note is
renamed too, and all wikilinks/sortspec/workspace paths referring to it
are updated. Existing duplicate groups are reported by ``--check`` and
are never rewritten silently, because the intended target of an
already-ambiguous ``[[Chat]]`` cannot be inferred reliably.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path

EXCLUDE_DIRS = {".obsidian", ".trash", ".dsh", ".git", "node_modules", "assets"}
FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.S)
SOURCE_RE = re.compile(r"(?m)^source:\s*(.+?)\s*$")
WIKILINK_RE = re.compile(r"(?<!\\)(!?)\[\[([^\[\]\n]+?)\]\]")


def read_text(path: Path) -> str:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return handle.read()


def write_text(path: Path, text: str) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def relative_label(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def markdown_files(root: Path) -> list[Path]:
    return sorted(
        path
        for path in root.rglob("*.md")
        if not any(part in EXCLUDE_DIRS for part in path.relative_to(root).parts)
    )


def is_content_note(text: str) -> bool:
    match = FRONTMATTER_RE.match(text)
    if not match:
        return False
    source = SOURCE_RE.search(match.group(1))
    return bool(source and source.group(1).strip().strip('"').strip("'"))


def content_notes(root: Path) -> list[Path]:
    notes: list[Path] = []
    for path in markdown_files(root):
        try:
            text = read_text(path)
        except OSError:
            continue
        if is_content_note(text):
            notes.append(path)
    return notes


def duplicate_groups(notes: list[Path]) -> dict[str, list[Path]]:
    groups: dict[str, list[Path]] = defaultdict(list)
    for path in notes:
        groups[path.name.casefold()].append(path)
    return {
        name: sorted(paths, key=lambda item: item.as_posix())
        for name, paths in sorted(groups.items())
        if len(paths) > 1
    }


def candidate_stem(path: Path, root: Path, used: set[str]) -> str:
    """Return a vault-unique stem, starting with the immediate parent prefix."""
    ancestors: list[str] = []
    current = path.parent
    while current != root and current.parent != current:
        ancestors.append(current.name)
        current = current.parent

    for depth in range(1, len(ancestors) + 1):
        prefix = " ".join(reversed(ancestors[:depth]))
        candidate = f"{prefix} {path.stem}"
        if candidate.casefold() not in used:
            return candidate

    base = f"{ancestors[0]} {path.stem}" if ancestors else path.stem
    counter = 2
    while f"{base} ({counter})".casefold() in used:
        counter += 1
    return f"{base} ({counter})"


def split_alias(inner: str) -> tuple[str, str, str]:
    position = inner.find("|")
    if position < 0:
        return inner, "", ""
    if position > 0 and inner[position - 1] == "\\":
        return inner[: position - 1], "\\|", inner[position + 1 :]
    return inner[:position], "|", inner[position + 1 :]


def mask_inline_code(line: str) -> str:
    chars = list(line)
    index = 0
    while index < len(chars):
        if chars[index] != "`":
            index += 1
            continue
        end = index
        while end < len(chars) and chars[end] == "`":
            end += 1
        run_length = end - index
        search = end
        close = -1
        while search < len(chars):
            if chars[search] != "`":
                search += 1
                continue
            close_end = search
            while close_end < len(chars) and chars[close_end] == "`":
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


def ambiguous_wikilinks(root: Path, groups: dict[str, list[Path]]) -> list[tuple[Path, int, str]]:
    """Return wikilinks whose bare target stem occurs in a duplicate group."""
    stems = {Path(name).stem for name in groups}
    hits: list[tuple[Path, int, str]] = []
    for path in markdown_files(root):
        text = read_text(path)
        lines = text.split("\n")
        in_fence = False
        for line_no, line in enumerate(lines, 1):
            stripped = line.lstrip()
            if stripped.startswith("```") or stripped.startswith("~~~"):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            masked = mask_inline_code(line)
            for match in WIKILINK_RE.finditer(masked):
                inner = line[match.start(2) : match.end(2)]
                target_and_fragment, _, _ = split_alias(inner)
                if "#" in target_and_fragment:
                    base, _ = target_and_fragment.split("#", 1)
                else:
                    base = target_and_fragment
                if "/" not in base and base.casefold() in stems:
                    hits.append((path, line_no, inner))
    return hits


def map_link_target(base: str, old_stem: str, new_stem: str) -> str | None:
    if base.casefold() == old_stem.casefold():
        return new_stem
    if "/" in base:
        prefix, leaf = base.rsplit("/", 1)
        suffix = ""
        leaf_stem = leaf
        if leaf.casefold().endswith(".md"):
            leaf_stem = leaf[:-3]
            suffix = ".md"
        if leaf_stem.casefold() == old_stem.casefold():
            return f"{prefix}/{new_stem}{suffix}"
    return None


def rewrite_wikilinks(text: str, old_stem: str, new_stem: str) -> tuple[str, int]:
    """Rename bare or path-qualified wikilink targets; keep aliases/fragments."""
    lines = text.split("\n")
    in_fence = False
    changed = 0
    for index, original_line in enumerate(lines):
        stripped = original_line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        masked = mask_inline_code(original_line)
        matches = list(WIKILINK_RE.finditer(masked))
        if not matches:
            continue
        new_line = original_line
        for match in reversed(matches):
            inner = original_line[match.start(2) : match.end(2)]
            target_and_fragment, separator, alias = split_alias(inner)
            if "#" in target_and_fragment:
                base, fragment = target_and_fragment.split("#", 1)
                fragment_part = f"#{fragment}"
            else:
                base, fragment_part = target_and_fragment, ""
            mapped = map_link_target(base, old_stem, new_stem)
            if mapped is None:
                continue
            new_inner = mapped + fragment_part + separator + alias
            replacement = match.group(1) + f"[[{new_inner}]]"
            new_line = (
                new_line[: match.start()] + replacement + new_line[match.end() :]
            )
            changed += 1
        lines[index] = new_line
    return "\n".join(lines), changed


def update_workspace_paths(root: Path, old_path: Path, new_path: Path) -> bool:
    workspace = root / ".obsidian" / "workspace.json"
    if not workspace.exists():
        return False
    text = read_text(workspace)
    old_relative = old_path.relative_to(root).as_posix()
    new_relative = new_path.relative_to(root).as_posix()
    if old_relative not in text:
        return False
    write_text(workspace, text.replace(old_relative, new_relative))
    return True


def rename_note(
    root: Path,
    old_path: Path,
    new_path: Path,
    *,
    dry_run: bool,
) -> tuple[int, bool]:
    """Rename one unique note and update all references to its old stem."""
    files = markdown_files(root)
    link_count = 0
    writes: list[tuple[Path, str]] = []
    for path in files:
        text = read_text(path)
        updated, count = rewrite_wikilinks(text, old_path.stem, new_path.stem)
        if count:
            link_count += count
            writes.append((path, updated))
    sortspec_changed = False
    sortspec = old_path.parent / "sortspec.md"
    if sortspec.exists():
        text = read_text(sortspec)
        lines = text.split("\n")
        for index, line in enumerate(lines):
            if line.strip() == old_path.stem:
                leading = line[: len(line) - len(line.lstrip())]
                lines[index] = leading + new_path.stem
                sortspec_changed = True
        if sortspec_changed:
            writes.append((sortspec, "\n".join(lines)))

    workspace_changed = False
    workspace = root / ".obsidian" / "workspace.json"
    if workspace.exists():
        workspace_changed = (
            old_path.relative_to(root).as_posix() in read_text(workspace)
        )

    if not dry_run:
        for path, text in writes:
            write_text(path, text)
        old_path.rename(new_path)
        if workspace_changed:
            update_workspace_paths(root, old_path, new_path)
    return link_count, sortspec_changed or workspace_changed


def command_check(root: Path, show_links: bool) -> int:
    notes = content_notes(root)
    groups = duplicate_groups(notes)
    if not groups:
        print("No duplicate translated note names.")
        return 0
    print(f"Duplicate translated note names: {len(groups)} group(s)")
    for name, paths in groups.items():
        print(f"{name}:")
        for path in paths:
            print(f"  {relative_label(path, root)}")
    if show_links:
        hits = ambiguous_wikilinks(root, groups)
        print(f"Ambiguous wikilinks to resolve: {len(hits)}")
        for path, line_no, inner in hits:
            print(f"  {relative_label(path, root)}:{line_no}: [[{inner}]]")
    print("Repair these groups before generating or relinking notes.")
    return 1


def command_target(root: Path, target_arg: str, dry_run: bool) -> int:
    target = Path(target_arg).expanduser()
    if not target.is_absolute():
        target = root / target
    target = target.resolve()
    try:
        target.relative_to(root)
    except ValueError:
        print(f"target is outside the vault: {target}", file=sys.stderr)
        return 2

    all_files = markdown_files(root)
    conflicts = [
        path
        for path in all_files
        if path.name.casefold() == target.name.casefold()
        and path.resolve() != target
    ]
    content_conflicts = [path for path in conflicts if is_content_note(read_text(path))]
    target_exists = target.exists()

    if target_exists:
        same_name = [
            path
            for path in all_files
            if path.name.casefold() == target.name.casefold()
        ]
        if len(same_name) > 1 or len(content_conflicts) > 1:
            print(
                "existing duplicate note names found; run --check --show-links first",
                file=sys.stderr,
            )
            return 2
        print(f"TARGET: {target}")
        return 0

    if len(conflicts) > 1 or len(content_conflicts) > 1:
        print(
            "existing duplicate note names found; run --check --show-links first",
            file=sys.stderr,
        )
        return 2

    if not conflicts:
        print(f"TARGET: {target}")
        return 0

    existing = conflicts[0]
    if existing in content_conflicts:
        used = {
            path.stem.casefold()
            for path in all_files
            if path.resolve() != existing.resolve()
        }
        target_stem = candidate_stem(target, root, used)
        used.add(target_stem.casefold())
        existing_stem = candidate_stem(existing, root, used)
        new_existing = existing.with_name(existing_stem + ".md")
        final_target = target.with_name(target_stem + ".md")
        if not dry_run:
            link_count, auxiliary_changed = rename_note(
                root, existing, new_existing, dry_run=False
            )
            print(
                f"Renamed {relative_label(existing, root)} -> "
                f"{relative_label(new_existing, root)} "
                f"({link_count} link(s) updated"
                + (", sortspec/workspace updated)" if auxiliary_changed else ")")
            )
        else:
            print(
                f"Would rename {relative_label(existing, root)} -> "
                f"{relative_label(new_existing, root)}"
            )
        print(f"TARGET: {final_target}")
        return 0

    used = {path.stem.casefold() for path in all_files}
    target_stem = candidate_stem(target, root, used)
    final_target = target.with_name(target_stem + ".md")
    print(
        f"warning: existing non-translated note {relative_label(existing, root)} "
        "has the same filename; it was left unchanged",
        file=sys.stderr,
    )
    print(f"TARGET: {final_target}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Detect duplicate note names and reserve unique target paths."
    )
    parser.add_argument("--vault", default=".", help="vault root (default: current directory)")
    parser.add_argument(
        "--check",
        action="store_true",
        help="list duplicate translated note names and exit non-zero if any",
    )
    parser.add_argument(
        "--show-links",
        action="store_true",
        help="with --check, list every wikilink that still uses an ambiguous bare name",
    )
    parser.add_argument(
        "--target",
        help="prospective target note; deduplicates its filename before translation",
    )
    parser.add_argument("--dry-run", action="store_true", help="print changes without writing")
    args = parser.parse_args()

    root = Path(args.vault).expanduser().resolve()
    if not root.is_dir():
        print(f"vault not found: {root}", file=sys.stderr)
        return 2
    if args.target:
        return command_target(root, args.target, args.dry_run)
    return command_check(root, args.show_links)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    raise SystemExit(main())
