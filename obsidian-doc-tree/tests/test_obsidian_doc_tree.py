"""Offline regression tests for the obsidian-doc-tree scaffold generator."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from obsidian_doc_tree import (  # noqa: E402
    ConflictError,
    NavNode,
    _assign_sibling_names,
    safe_component,
    scaffold_from_html,
    sortspec_text,
)

URL = "https://example.test/docs/index.html"
ANTORA_HTML = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<nav class="nav-menu"><ul class="nav-list"><li class="nav-item"><ul class="nav-list">
  <li class="nav-item"><span class="nav-text">Guide Home</span>
    <ul class="nav-list">
      <li class="nav-item"><a class="nav-link" href="guide/welcome.html">Welcome</a></li>
      <li class="nav-item"><a class="nav-link" href="guide/tour.html">Guide: Tour</a></li>
    </ul>
  </li>
  <li class="nav-item"><a class="nav-link" href="start/index.html">Start Here</a>
    <ul class="nav-list">
      <li class="nav-item"><a class="nav-link" href="start/basics.html">Basics</a></li>
      <li class="nav-item"><a class="nav-link" href="start/advanced.html">Advanced Details</a>
        <ul class="nav-list">
          <li class="nav-item"><a class="nav-link" href="start/deep.html">Deep Dive</a></li>
        </ul>
      </li>
    </ul>
  </li>
  <li class="nav-item"><a class="nav-link" href="single/index.html">Single</a>
    <ul class="nav-list">
      <li class="nav-item"><a class="nav-link" href="single/only.html">Only Child</a></li>
    </ul>
  </li>
  <li class="nav-item"><a class="nav-link" href="end.html">The End</a></li>
  <li class="nav-item"><a class="nav-link" href="https://other.test/shared">External Docs</a></li>
</ul></li></ul></nav>
</body></html>"""

GENERIC_HTML = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<nav class="navbar"><ul>
  <li><a href="https://outside.test/a">Outside A</a></li><li><a href="https://outside.test/b">Outside B</a></li>
  <li><a href="https://outside.test/c">Outside C</a></li><li><a href="https://outside.test/d">Outside D</a></li>
  <li><a href="https://outside.test/e">Outside E</a></li><li><a href="https://outside.test/f">Outside F</a></li>
</ul></nav>
<aside class="docs-sidebar"><ul>
  <li><a href="/docs/">Home</a></li>
  <li><a href="/docs/guide/">Guide</a>
    <ul><li><a href="/docs/guide/a.html">Alpha</a></li><li><a href="/docs/guide/b.html">Beta</a></li></ul>
  </li>
</ul></aside>
</body></html>"""


class VaultCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self._tmp.name) / "vault"
        self.vault.mkdir()
        (self.vault / ".obsidian").mkdir()
        (self.vault / ".obsidian" / "app.json").write_text("{}", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def md_files(self):
        return sorted(p for p in self.vault.rglob("*.md") if ".obsidian" not in p.parts)


class NamingTests(unittest.TestCase):
    def test_windows_safe_substitutions(self):
        self.assertEqual(safe_component("Guide: Tour"), "Guide： Tour")
        self.assertEqual(safe_component("Agent<I, O> (Incubating)"), "Agent＜I, O＞ (Incubating)")
        self.assertEqual(safe_component("Why/How?"), "Why／How？")
        self.assertEqual(safe_component("CON.txt"), "_CON.txt")
        self.assertEqual(safe_component(" trailing... "), "trailing")

    def test_collision_after_sanitising_gets_suffix(self):
        nodes = [NavNode("A:B"), NavNode("A：B"), NavNode("A：B")]
        _assign_sibling_names(nodes)
        self.assertEqual([n.name for n in nodes], ["A：B", "A：B (2)", "A：B (3)"])

    def test_long_component_is_utf8_bounded(self):
        name = safe_component("文档" * 100)
        self.assertLessEqual(len(name.encode("utf-8")), 160)
        self.assertRegex(name, r"-[0-9a-f]{8}$")


class AntoraScaffoldTests(VaultCase):
    def test_full_lifecycle_and_exact_results(self):
        result = scaffold_from_html(ANTORA_HTML.encode(), URL, self.vault)
        self.assertEqual(result["adapter"], "antora")
        self.assertEqual(result["counts"], {
            "tree_nodes": 11, "directories": 4, "leaf_notes": 7,
            "folder_notes": 3, "sortspecs": 3, "exempt_dirs": 2,
        })
        self.assertEqual(result["created"], {"directories": 4, "leaf_notes": 7, "folder_notes": 3, "sortspecs": 3})
        self.assertEqual(result["validation"], "passed")
        self.assertEqual(set(result["exempt_dirs"]), {"Start Here/Advanced Details", "Single"})

        leaf = self.vault / "Guide Home" / "Guide： Tour.md"
        self.assertTrue(leaf.is_file())
        self.assertEqual(leaf.stat().st_size, 0)
        self.assertTrue((self.vault / "The End.md").is_file())
        self.assertTrue((self.vault / "External Docs.md").is_file())
        self.assertFalse((self.vault / "Guide Home" / "Guide Home.md").exists())

        folder_note = self.vault / "Start Here" / "Start Here.md"
        self.assertTrue(folder_note.is_file())
        self.assertEqual(folder_note.stat().st_size, 0)
        self.assertEqual((self.vault / "Start Here" / "Advanced Details" / "Advanced Details.md").stat().st_size, 0)
        self.assertEqual((self.vault / "Single" / "Single.md").stat().st_size, 0)

        self.assertEqual(
            (self.vault / "sortspec.md").read_text(encoding="utf-8"),
            sortspec_text(["Guide Home", "Start Here", "Single", "The End", "External Docs"]),
        )
        self.assertEqual(
            (self.vault / "Start Here" / "sortspec.md").read_text(encoding="utf-8"),
            "---\nsorting-spec: |-\n  Basics\n  Advanced Details\n---\n",
        )
        for d in ("Start Here/Advanced Details", "Single"):
            self.assertFalse((self.vault / d / "sortspec.md").exists())
        for p in self.md_files():
            text = p.read_text(encoding="utf-8")
            if p.name == "sortspec.md":
                self.assertNotIn("\n  sortspec\n", text)
            else:
                self.assertEqual(p.stat().st_size, 0)
        self.assertEqual(len(self.md_files()), 13)

    def test_second_run_is_idempotent(self):
        scaffold_from_html(ANTORA_HTML.encode(), URL, self.vault)
        before = {p.relative_to(self.vault).as_posix(): p.read_bytes() for p in self.md_files()}
        again = scaffold_from_html(ANTORA_HTML.encode(), URL, self.vault)
        self.assertEqual(again["created"], {"directories": 0, "leaf_notes": 0, "folder_notes": 0, "sortspecs": 0})
        self.assertEqual(again["existing"]["empty_notes"], 10)
        self.assertEqual(again["existing"]["identical_sortspecs"], 3)
        self.assertEqual(again["warnings"], [])
        after = {p.relative_to(self.vault).as_posix(): p.read_bytes() for p in self.md_files()}
        self.assertEqual(before, after)
        self.assertEqual((self.vault / ".obsidian" / "app.json").read_text(encoding="utf-8"), "{}")

    def test_dry_run_writes_nothing(self):
        result = scaffold_from_html(ANTORA_HTML.encode(), URL, self.vault, dry_run=True)
        self.assertEqual(result["would_create"], {"directories": 4, "leaf_notes": 7, "folder_notes": 3, "sortspecs": 3})
        self.assertEqual(self.md_files(), [])
        self.assertEqual(sorted(p.name for p in self.vault.iterdir()), [".obsidian"])

    def test_conflict_aborts_without_overwriting_anything(self):
        scaffold_from_html(ANTORA_HTML.encode(), URL, self.vault)
        protected = self.vault / "Start Here" / "Basics.md"
        protected.write_text("user content", encoding="utf-8")
        sort = self.vault / "sortspec.md"
        sort.write_text("user sort custom", encoding="utf-8")
        with self.assertRaises(ConflictError) as ctx:
            scaffold_from_html(ANTORA_HTML.encode(), URL, self.vault)
        self.assertEqual(len(ctx.exception.conflicts), 2)
        self.assertEqual(protected.read_text(encoding="utf-8"), "user content")
        self.assertEqual(sort.read_text(encoding="utf-8"), "user sort custom")

    def test_overwrite_sortspec_never_touches_documents(self):
        scaffold_from_html(ANTORA_HTML.encode(), URL, self.vault)
        sort = self.vault / "Guide Home" / "sortspec.md"
        sort.write_text("old sort data\n", encoding="utf-8")
        protected = self.vault / "Guide Home" / "Welcome.md"
        protected.write_text("keep me", encoding="utf-8")
        with self.assertRaises(ConflictError):
            scaffold_from_html(ANTORA_HTML.encode(), URL, self.vault, overwrite_sortspec=True)
        self.assertEqual(protected.read_text(encoding="utf-8"), "keep me")
        self.assertEqual(sort.read_text(encoding="utf-8"), "old sort data\n")
        protected.write_text("", encoding="utf-8")
        result = scaffold_from_html(ANTORA_HTML.encode(), URL, self.vault, overwrite_sortspec=True)
        self.assertEqual(result["would_replace_sortspecs"], ["Guide Home/sortspec.md"])
        self.assertEqual(sort.read_text(encoding="utf-8"), sortspec_text(["Welcome", "Guide： Tour"]))

    def test_non_vault_is_rejected(self):
        plain = Path(self._tmp.name) / "plain"
        plain.mkdir()
        with self.assertRaises(ConflictError) as ctx:
            scaffold_from_html(ANTORA_HTML.encode(), URL, plain)
        self.assertIn("Not an Obsidian vault", ctx.exception.conflicts[0])


class GenericAdapterTests(VaultCase):
    def test_generic_nested_list_fallback(self):
        result = scaffold_from_html(GENERIC_HTML.encode(), "https://example.test/docs/", self.vault)
        self.assertEqual(result["adapter"], "generic-list")
        self.assertEqual(result["counts"]["directories"], 1)
        self.assertEqual(result["counts"]["leaf_notes"], 3)
        self.assertEqual(result["counts"]["folder_notes"], 1)
        self.assertEqual(result["counts"]["sortspecs"], 2)
        self.assertTrue((self.vault / "Guide" / "Guide.md").is_file())
        self.assertEqual(
            (self.vault / "sortspec.md").read_text(encoding="utf-8"),
            "---\nsorting-spec: |-\n  Home\n  Guide\n---\n",
        )
        self.assertEqual(
            (self.vault / "Guide" / "sortspec.md").read_text(encoding="utf-8"),
            "---\nsorting-spec: |-\n  Alpha\n  Beta\n---\n",
        )

    def test_explicit_xpath(self):
        html = b"""<html><body><div id='my-tree'><ul><li><a href='/a'>A</a></li><li><a href='/b'>B</a></li></ul></div></body></html>"""
        result = scaffold_from_html(html, "https://example.test/docs/index.html", self.vault,
                                    nav_xpath="//div[@id='my-tree']")
        self.assertEqual(result["counts"]["leaf_notes"], 2)
        self.assertEqual(result["counts"]["sortspecs"], 1)
        self.assertEqual(result["adapter"], "generic-list")


if __name__ == "__main__":
    unittest.main()
