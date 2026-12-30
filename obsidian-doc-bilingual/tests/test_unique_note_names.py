"""Regression tests for duplicate note-name handling.

Run with:
    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_ROOT / "scripts" / "unique_note_names.py"

_spec = importlib.util.spec_from_file_location("unique_note_names_under_test", SCRIPT)
unn = importlib.util.module_from_spec(_spec)
sys.modules["unique_note_names_under_test"] = unn
_spec.loader.exec_module(unn)


def note(title: str, source: str, body: str = "") -> str:
    return (
        "---\n"
        f"title: {title}\n"
        f"source: {source}\n"
        "---\n\n"
        f"# {title}\n\n"
        f"{body}"
    )


class UniqueNoteNameTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="note-names-test-")
        self.root = Path(self._tmp.name)
        self._argv = sys.argv

    def tearDown(self) -> None:
        sys.argv = self._argv
        self._tmp.cleanup()

    def run_script(self, *args: str) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        sys.argv = ["unique_note_names.py", "--vault", str(self.root), *args]
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = unn.main()
        return code, stdout.getvalue(), stderr.getvalue()

    def write(self, relative: str, content: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def test_check_reports_only_duplicate_translated_notes(self) -> None:
        self.write("A/Chat.md", note("Chat", "https://example.com/a.html"))
        self.write("B/Chat.md", note("Chat", "https://example.com/b.html"))
        self.write("A/sortspec.md", "---\nsorting-spec: |-\n  Chat\n---\n")
        self.write("B/sortspec.md", "---\nsorting-spec: |-\n  Chat\n---\n")
        self.write("labs/target/code.md", "sample")

        code, stdout, _ = self.run_script("--check")
        self.assertEqual(code, 1)
        self.assertIn("1 group(s)", stdout)
        self.assertIn("A/Chat.md", stdout)
        self.assertIn("B/Chat.md", stdout)
        self.assertNotIn("sortspec.md", stdout)
        self.assertNotIn("code.md", stdout)

    def test_check_can_list_ambiguous_wikilinks(self) -> None:
        self.write("A/Chat.md", note("Chat", "https://example.com/a.html"))
        self.write("B/Chat.md", note("Chat", "https://example.com/b.html"))
        self.write(
            "Guide.md",
            "参考 [[Chat|聊天]]，标题 [[Chat#小节|小节]]。\n\n"
            "行内代码：`[[Chat]]`\n\n"
            "```markdown\n[[Chat]]\n```\n",
        )

        code, stdout, _ = self.run_script("--check", "--show-links")
        self.assertEqual(code, 1)
        self.assertIn("Ambiguous wikilinks to resolve: 2", stdout)
        self.assertIn("Guide.md:1: [[Chat|聊天]]", stdout)
        self.assertIn("Guide.md:1: [[Chat#小节|小节]]", stdout)
        self.assertNotIn("行内代码", stdout)
        self.assertNotIn("```markdown", stdout)

    def test_target_renames_existing_note_and_updates_references(self) -> None:
        old = self.write(
            "Providers/Ollama/Embeddings.md",
            note(
                "嵌入",
                "https://example.com/ollama/embeddings.html",
                "## 运行时选项（Runtime Options）\n\n正文。\n",
            ),
        )
        self.write(
            "Providers/Ollama/sortspec.md",
            "---\nsorting-spec: |-\n  Embeddings\n---\n",
        )
        guide = self.write(
            "Guide.md",
            (
                "---\n"
                "title: Guide\n"
                "---\n\n"
                "参考 [[Embeddings|嵌入]]。\n\n"
                "| 场景 | 值 |\n"
                "| --- | --- |\n"
                "| 标题 | [[Embeddings#运行时选项（Runtime Options）\\|运行时]] |\n\n"
                "行内代码：`[[Embeddings]]`\n\n"
                "```markdown\n"
                "[[Embeddings]]\n"
                "```\n"
            ),
        )
        workspace = self.write(
            ".obsidian/workspace.json",
            '{"file": "Providers/Ollama/Embeddings.md"}',
        )

        code, stdout, _ = self.run_script("--target", "Providers/OpenAI/Embeddings.md")
        self.assertEqual(code, 0, stdout)
        renamed = self.root / "Providers/Ollama/Ollama Embeddings.md"
        self.assertFalse(old.exists())
        self.assertTrue(renamed.exists())
        target = (self.root / "Providers/OpenAI/OpenAI Embeddings.md").resolve()
        self.assertIn(f"TARGET: {target}", stdout)

        guide_after = guide.read_text(encoding="utf-8")
        self.assertIn("[[Ollama Embeddings|嵌入]]", guide_after)
        self.assertIn(
            "[[Ollama Embeddings#运行时选项（Runtime Options）\\|运行时]]",
            guide_after,
        )
        self.assertIn("行内代码：`[[Embeddings]]`", guide_after)
        self.assertIn("```markdown\n[[Embeddings]]\n```", guide_after)
        self.assertIn(
            "  Ollama Embeddings\n",
            (self.root / "Providers/Ollama/sortspec.md").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "Providers/Ollama/Ollama Embeddings.md",
            workspace.read_text(encoding="utf-8"),
        )

    def test_target_without_collision_is_unchanged(self) -> None:
        code, stdout, _ = self.run_script("--target", "Providers/OpenAI/Embeddings.md")
        self.assertEqual(code, 0)
        expected = (self.root / "Providers/OpenAI/Embeddings.md").resolve()
        self.assertIn(f"TARGET: {expected}", stdout)

    def test_target_refuses_preexisting_duplicate_group(self) -> None:
        first = self.write("A/Chat.md", note("Chat", "https://example.com/a.html"))
        second = self.write("B/Chat.md", note("Chat", "https://example.com/b.html"))
        before = {path: path.read_bytes() for path in (first, second)}

        code, _, stderr = self.run_script("--target", "C/Chat.md")
        self.assertEqual(code, 2)
        self.assertIn("existing duplicate note names", stderr)
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content)
        self.assertFalse((self.root / "C/Chat.md").exists())

    def test_target_with_non_translated_conflict_prefixes_only_target(self) -> None:
        existing = self.write("Notes/Embeddings.md", "plain note\n")

        code, stdout, stderr = self.run_script(
            "--target", "Providers/OpenAI/Embeddings.md"
        )
        self.assertEqual(code, 0)
        self.assertTrue(existing.exists())
        self.assertEqual(existing.read_text(encoding="utf-8"), "plain note\n")
        target = (self.root / "Providers/OpenAI/OpenAI Embeddings.md").resolve()
        self.assertIn(f"TARGET: {target}", stdout)
        self.assertIn("non-translated note", stderr)

    def test_target_rename_dry_run_does_not_write(self) -> None:
        old = self.write(
            "Providers/Ollama/Embeddings.md",
            note("嵌入", "https://example.com/ollama/embeddings.html"),
        )
        guide = self.write("Guide.md", "参考 [[Embeddings|嵌入]]。\n")
        before = (old.read_bytes(), guide.read_bytes())

        code, stdout, _ = self.run_script(
            "--target", "Providers/OpenAI/Embeddings.md", "--dry-run"
        )
        self.assertEqual(code, 0)
        self.assertIn("Would rename", stdout)
        self.assertEqual((old.read_bytes(), guide.read_bytes()), before)

    def test_candidate_uses_more_ancestors_when_parent_prefix_collides(self) -> None:
        path = self.root / "team/Providers/Embeddings.md"
        self.assertEqual(
            unn.candidate_stem(path, self.root, {"Other.md"}),
            "Providers Embeddings",
        )
        self.assertEqual(
            unn.candidate_stem(path, self.root, {"providers embeddings"}),
            "team Providers Embeddings",
        )


if __name__ == "__main__":
    unittest.main()
