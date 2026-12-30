"""Regression tests for relink_vault.py block-anchor and table-alias support.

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
SCRIPT = SKILL_ROOT / "scripts" / "relink_vault.py"

_spec = importlib.util.spec_from_file_location("relink_vault_under_test", SCRIPT)
rv = importlib.util.module_from_spec(_spec)
sys.modules["relink_vault_under_test"] = rv
_spec.loader.exec_module(rv)

PAGE_URL = "https://example.com/docs/page.html"

HTML = """<!DOCTYPE html><html><body><main>
<h1 id="top">Page</h1>
<h2 id="section-one">Section One</h2>
<p>Some intro paragraph.</p>
<div id="architecture" class="imageblock"><div class="content"><svg><title>MCP clients and servers in a Spring AI application</title><desc>Diagram text that is not in the note.</desc><text>host</text></svg></div></div>
<p id="para-id">This is a <a href="/x">linked phrase</a> in a paragraph with <code>some_code</code>.</p>
<table id="formats" class="tableblock"><caption>Table 1. Formats</caption><thead><tr><th>Name</th><th>Description</th></tr></thead><tbody><tr><td>MP3</td><td>MP3, 22.05 kHz, 32 kbps</td></tr><tr><td>WAV</td><td>WAV, 16 kHz</td></tr></tbody></table>
<div id="warning-id" class="admonitionblock warning"><table><tr><td class="icon"><i title="Warning"></i></td><td class="content"><div class="paragraph"><p>Do not do this dangerous thing in production.</p></div></td></tr></table></div>
<ul id="steps-id"><li>First step</li><li>Second step</li></ul>
<div id="code-id" class="listingblock"><div class="content"><pre class="highlight"><code>System.out.println("hi");</code></pre></div></div>
<h2 id="another-section">Another Section</h2>
</main></body></html>"""

PAGE_MD = """---
title: 页面
source: https://example.com/docs/page.html
layout: zh-fold
link_mode: auto
---

# 页面（Page）

## 小节一（Section One）

这是中文段落。

> [!quote]- 英文原文
> This is a Chinese paragraph's English original.

![中文示意图](<assets/Page 01.svg>)

*图 1 — 中文说明（MCP clients and servers in a Spring AI application）*

中文链接段落，参见[链接文字](https://example.com/docs/page.html#section-one)。

> [!quote]- 英文原文
> English link paragraph, see [link text](https://example.com/docs/page.html#section-one).

这是用手工块 ID 标记的段落。 ^manually-tagged

> [!quote]- 英文原文
> This paragraph was tagged by hand.

这是另一个中文段落。

> [!quote]- 英文原文
> This is a linked phrase in a paragraph with `some_code`.

## 表格（Tables）

| 名称 | 说明 |
| --- | --- |
| MP3 | MP3，22.05 kHz，32 kbps |
| WAV | WAV，16 kHz |

> [!quote]- 英文原文
> | Name | Description |
> | --- | --- |
> | MP3 | MP3, 22.05 kHz, 32 kbps |
> | WAV | WAV, 16 kHz |

## 警告（Warning）

> [!warning] 注意
> 不要在 production 中做这个危险操作。

> [!quote]- 英文原文
> Do not do this dangerous thing in production.

## 步骤（Steps）

- 第一步。

- 第二步。

> [!quote]- 英文原文
> - First step
> - Second step

## 代码（Code）

```java
System.out.println("hi");
```

## 其它（Other）

段落一。

> [!quote]- 英文原文
> Some unrelated text.
"""

OTHER_MD = """---
title: 其它
---

# 其它

段落链接：[原段落](https://example.com/docs/page.html#para-id)

示意图：[架构图](https://example.com/docs/page.html#architecture)

表格：[格式表](https://example.com/docs/page.html#formats)

提示：[警告](https://example.com/docs/page.html#warning-id)

列表：[步骤](https://example.com/docs/page.html#steps-id)

代码：[代码块](https://example.com/docs/page.html#code-id)

标题：[小节](https://example.com/docs/page.html#section-one)

已有块：[手工标记](https://example.com/docs/page.html#manually-tagged)

| 列 | 值 |
| --- | --- |
| 表格链接 | [格式](https://example.com/docs/page.html#formats) |
| 标题链接 | [小节一](https://example.com/docs/page.html#section-one) |
| 普通链接 | [页面](https://example.com/docs/page.html) |
"""


class RelinkBlockAnchorTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="relink-test-")
        self.root = Path(self._tmp.name)
        (self.root / "Page.md").write_text(PAGE_MD, encoding="utf-8")
        (self.root / "Other.md").write_text(OTHER_MD, encoding="utf-8")
        self._fetch = rv.fetch_html
        self._argv = sys.argv
        rv.fetch_html = lambda url, insecure=False: HTML if url == PAGE_URL else None

    def tearDown(self) -> None:
        rv.fetch_html = self._fetch
        sys.argv = self._argv
        self._tmp.cleanup()

    def run_script(self, *extra: str) -> tuple[int, str]:
        output = io.StringIO()
        sys.argv = ["relink_vault.py", "--vault", str(self.root), *extra]
        with contextlib.redirect_stdout(output):
            code = rv.main()
        return code, output.getvalue()

    def read(self, name: str) -> str:
        return (self.root / name).read_text(encoding="utf-8")

    def test_block_ids_created_and_links_rewritten(self) -> None:
        code, output = self.run_script()
        self.assertEqual(code, 0, output)
        page = self.read("Page.md")
        other = self.read("Other.md")

        self.assertIn("![中文示意图](<assets/Page 01.svg>) ^architecture", page)
        self.assertIn("| WAV | WAV，16 kHz |\n\n^formats\n\n> [!quote]- 英文原文", page)
        self.assertIn("> 不要在 production 中做这个危险操作。\n\n^warning-id\n\n> [!quote]", page)
        self.assertIn("- 第二步。\n\n^steps-id\n\n> [!quote]", page)
        self.assertIn('```java\nSystem.out.println("hi");\n```\n\n^code-id\n\n## 其它', page)
        self.assertIn("这是另一个中文段落。 ^para-id", page)

        self.assertIn("[[Page#^para-id|原段落]]", other)
        self.assertIn("[[Page#^architecture|架构图]]", other)
        self.assertIn("[[Page#^formats|格式表]]", other)
        self.assertIn("[[Page#^warning-id|警告]]", other)
        self.assertIn("[[Page#^steps-id|步骤]]", other)
        self.assertIn("[[Page#^code-id|代码块]]", other)
        self.assertIn("[[Page#小节一（Section One）|小节]]", other)
        self.assertIn("[[Page#^manually-tagged|手工标记]]", other)
        self.assertIn("[[Page#^formats\\|格式]]", other)
        self.assertIn("[[Page#小节一（Section One）\\|小节一]]", other)
        self.assertIn("[[Page\\|页面]]", other)

        self.assertIn("Added 6 block id(s).", output)
        self.assertIn("Changed 13 link(s).", output)

        code2, output2 = self.run_script()
        self.assertEqual(code2, 0, output2)
        self.assertIn("No links to relink.", output2)
        self.assertEqual(page, self.read("Page.md"))
        self.assertEqual(other, self.read("Other.md"))

    def test_dry_run_does_not_write(self) -> None:
        before_page = self.read("Page.md")
        before_other = self.read("Other.md")
        code, output = self.run_script("--dry-run")
        self.assertEqual(code, 0, output)
        self.assertIn("Added 6 block id(s). (dry run, no write)", output)
        self.assertIn("Changed 13 link(s). (dry run, no write)", output)
        self.assertEqual(before_page, self.read("Page.md"))
        self.assertEqual(before_other, self.read("Other.md"))

    def test_existing_table_heading_links_get_aliases(self) -> None:
        other = self.read("Other.md")
        other += (
            "\n表格外的标题链接保持不变：[[Page#小节一（Section One）]]\n"
            "\n| 场景 | 值 |\n"
            "| --- | --- |\n"
            "| 中文标题 | [[Page#小节一（Section One）]] |\n"
            "| 已有别名 | [[Page#小节一（Section One）\\|已有别名]] |\n"
            "| 整篇笔记 | [[Page]] |\n"
            "| 块锚点 | [[Page#^formats]] |\n"
            "| 行内代码 | `[[Page#小节一（Section One）]]` |\n"
            "\n"
            "> [!quote]- 英文原文\n"
            "> | Heading | Value |\n"
            "> | --- | --- |\n"
            "> | Section | [[Page#小节一（Section One）]] |\n"
            "> | Existing alias | [[Page#小节一（Section One）\\|Existing alias]] |\n"
            "> | Inline code | `[[Page#小节一（Section One）]]` |\n"
        )
        (self.root / "Other.md").write_text(other, encoding="utf-8")

        code, output = self.run_script()
        self.assertEqual(code, 0, output)
        other_after = self.read("Other.md")
        self.assertIn("表格外的标题链接保持不变：[[Page#小节一（Section One）]]", other_after)
        self.assertIn("| 中文标题 | [[Page#小节一（Section One）\\|小节一]] |", other_after)
        self.assertIn(
            "| 已有别名 | [[Page#小节一（Section One）\\|已有别名]] |",
            other_after,
        )
        self.assertIn("| 整篇笔记 | [[Page]] |", other_after)
        self.assertIn("| 块锚点 | [[Page#^formats]] |", other_after)
        self.assertIn("| 行内代码 | `[[Page#小节一（Section One）]]` |", other_after)
        self.assertIn(
            "> | Section | [[Page#小节一（Section One）\\|Section One]] |",
            other_after,
        )
        self.assertIn(
            "> | Existing alias | [[Page#小节一（Section One）\\|Existing alias]] |",
            other_after,
        )
        self.assertIn(
            "> | Inline code | `[[Page#小节一（Section One）]]` |", other_after
        )
        self.assertIn(
            "Other.md: [[Page#小节一（Section One）]] -> "
            "[[Page#小节一（Section One）\\|小节一]]",
            output,
        )
        self.assertIn("Aliased 2 table heading link(s).", output)
        self.assertIn("Changed 13 link(s).", output)

        code2, output2 = self.run_script()
        self.assertEqual(code2, 0, output2)
        self.assertIn("No links to relink.", output2)
        self.assertEqual(other_after, self.read("Other.md"))

    def test_table_heading_alias_dry_run_does_not_write(self) -> None:
        other = self.read("Other.md")
        other += (
            "\n| 场景 | 值 |\n"
            "| --- | --- |\n"
            "| 中文标题 | [[Page#小节一（Section One）]] |\n"
        )
        (self.root / "Other.md").write_text(other, encoding="utf-8")
        before = self.read("Other.md")
        code, output = self.run_script("--dry-run")
        self.assertEqual(code, 0, output)
        self.assertIn(
            "Aliased 1 table heading link(s). (dry run, no write)", output
        )
        self.assertEqual(before, self.read("Other.md"))

    def test_unresolved_anchor_warns_and_keeps_external_link(self) -> None:
        other = self.read("Other.md")
        other += "\n[不存在](https://example.com/docs/page.html#nowhere)\n"
        other += "[无标题](https://example.com/docs/page.html#another-section)\n"
        (self.root / "Other.md").write_text(other, encoding="utf-8")
        code, output = self.run_script()
        self.assertEqual(code, 2)
        self.assertIn("[不存在](https://example.com/docs/page.html#nowhere)", self.read("Other.md"))
        self.assertIn("[无标题](https://example.com/docs/page.html#another-section)", self.read("Other.md"))
        self.assertIn("anchor not found: https://example.com/docs/page.html#nowhere", output)
        self.assertIn("heading not matched for 'Another Section'", output)

    def test_existing_block_id_on_target_block_is_reused(self) -> None:
        page = self.read("Page.md").replace(
            "> [!quote]- 英文原文\n> | Name | Description |",
            "^existing-formats-id\n\n> [!quote]- 英文原文\n> | Name | Description |",
        )
        (self.root / "Page.md").write_text(page, encoding="utf-8")
        other = self.read("Other.md").replace(
            "https://example.com/docs/page.html#formats",
            "https://example.com/docs/page.html#formats-alias",
        )
        (self.root / "Other.md").write_text(other, encoding="utf-8")
        rv.fetch_html = lambda url, insecure=False: (
            HTML.replace('id="formats"', 'id="formats-alias"') if url == PAGE_URL else None
        )
        code, output = self.run_script()
        self.assertEqual(code, 0, output)
        page_after = self.read("Page.md")
        self.assertEqual(page_after.count("^existing-formats-id"), 1)
        self.assertNotIn("^formats-alias", page_after)
        self.assertIn("[[Page#^existing-formats-id|格式表]]", self.read("Other.md"))
        self.assertNotIn("Added 6 block id(s).", output)

    def test_duplicate_note_names_warn(self) -> None:
        duplicate_dir = self.root / "Other Folder"
        duplicate_dir.mkdir()
        (duplicate_dir / "Page.md").write_text(
            "---\n"
            "title: 页面副本\n"
            "source: https://example.com/docs/page-copy.html\n"
            "---\n\n"
            "# 页面副本\n",
            encoding="utf-8",
        )

        code, output = self.run_script()
        self.assertEqual(code, 2)
        self.assertIn("duplicate note name 'Page'", output)
        self.assertIn("unique_note_names.py --check --show-links", output)


if __name__ == "__main__":
    unittest.main()
