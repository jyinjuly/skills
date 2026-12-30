---
name: obsidian-doc-bilingual
description: 抓取英文文档并翻译成中文，输出中英对照的 Markdown 笔记，适用于 Obsidian。可处理 Spring AI 参考文档或任意静态英文文档站。当用户给出“源文档”和“目标文档”，要求抓取网页、写入指定笔记并翻译（原文与译文共存）时使用。参数：source（URL 或本地文件路径）与 target（.md 目标路径），可选 assets/layout/link_mode。
---

# 英文文档中英对照 Markdown

抓取一篇英文文档，转换成以中文为主、英文原文折叠保留的 Markdown 笔记，并自动下载图片、维护跨文档链接（包括标题锚点和非标题块锚点）。脚本不绑定站点；Spring AI 的站点特征（`docs.spring.io`、`_images/`、`Spring AI` 标签）集中在 `config.json` 里，换站点时改配置即可。

## 输入参数

| 参数 | 必填 | 说明 |
| --- | --- | --- |
| `source` | 是 | 源文档。`https://` URL，或本地 `.html` / `.md` / `.adoc` 路径。 |
| `target` | 是 | 目标笔记路径，通常是 vault 内的 `.md` 文件。父目录不存在时创建。写入前按“同名文档与命名唯一性”规则去重，最终路径以脚本输出的 `TARGET:` 为准。 |
| `assets` | 否 | 图片目录，默认 `<target 所在目录>/assets`。 |
| `layout` | 否 | 版式：`zh-fold`（默认，中文为主 + 折叠英文）或 `interleaved`（逐段交错）。 |
| `link_mode` | 否 | 跨文档链接：`auto`（默认）、`source`（全部源站锚点）、`local`（全部本地标题/块锚点）。 |
| `overwrite` | 否 | 目标已存在且非空时是否覆盖，默认 `false`。 |

用户只说“用这个 skill”但缺少参数时，先问清 `source` 与 `target`，不要自行猜测目标路径。参数解析规则：

- 带标签时以标签为准：`源文档：` / `source:`、`目标文档：` / `target:`。
- 只有两个裸参数时：URL 或已存在的非 `.md` 文件为 `source`；以 `.md` 结尾、位于 vault 内的路径为 `target`。
- 同一句话里“源在前、目标在后”只是无标签时的兜底判断。
- `overwrite` 只有用户明确说“覆盖/重写”时才为真。

## 配置文件

skill 根目录的 `config.json` 是站点预设，脚本会自动读取：

```json
{
  "project": "Spring AI",
  "assets": {
    "include": ["_images/"],
    "exclude": ["/_/img/"]
  }
}
```

- `project`：写入 frontmatter 的 `project` 值。
- `assets.include`：图片 URL 含任一子串才保留；空数组表示不过滤。
- `assets.exclude`：图片 URL 含任一子串则丢弃，用来排除 logo、favicon 等。

换到别的文档站时改这个文件即可；命令行 `--include/--exclude` 可临时覆盖。

## 同名文档与命名唯一性

Obsidian 的 `[[笔记]]`、`[[笔记#标题]]` 默认按文件名解析。不同目录出现同名 `.md` 时，短链接会产生歧义，甚至链到错误提供方。本 skill 的规则是：**只要 vault 内存在同名文档，就把同名文档重命名为 `<父目录名> <原文件名>.md`**；如果加上父目录名后仍然重名，就继续向前拼接更上层目录名，最后才用 `(2)` 之类的序号兜底。

- `scripts/unique_note_names.py --check`：扫描带 `source` frontmatter 的翻译文档，列出同名分组；有同名时退出码为 1。`sortspec.md` 以及没有 `source` 的普通笔记不计入翻译文档分组。
- `scripts/unique_note_names.py --check --show-links`：在检查结果后列出所有仍使用同名短名的 wikilink 位置，便于逐条判断旧链接应指向组内哪一篇。
- `scripts/unique_note_names.py --target <target>`：写入前预检并“预定”目标路径。
  - 没有同名文档：原样输出 `TARGET: ...`。
  - 同名的是唯一一篇已有翻译文档：把已有文档改名为 `<父目录名> <原名>.md`（必要时继续加祖先目录前缀），同步更新全库 wikilink、同目录 `sortspec.md` 条目和 `.obsidian/workspace.json` 路径，并给新目标返回对应的父目录前缀名。
  - 同名的是普通非翻译 Markdown：保留原文件不动，只把新目标改成父目录前缀名，并在 stderr 警告。
  - 已经存在多个同名翻译文档：脚本拒绝自动改名（无法可靠判断旧的 `[[Chat]]` 原本指哪一篇），退出码为 2；此时先按下面的“已有同名组修复”处理，再继续。
- `--dry-run` 可预览改名结果但不写入。

**已有同名组修复**：绝对不能按文件名全局替换成某一个新名字。逐条确定旧 wikilink 的真实目标，证据优先级如下：

1. 链接别名中的提供方名或标题文字（如 `[[Chat|Anthropic Chat]]`）。
2. 所在文档及其目录的提供方上下文（提供方目录内的 `[[Chat|...]]` 通常指向本目录的 `Chat`）。
3. 表格行或章节上下文：提供方总表按“提供方行”判断；Upgrading 文档按所在提供方小节判断；Audio Models 的实现列按源页顺序判断。
4. 表内/页内标题锚点：如 Mistral AI 或 Ollama 的 `Chat` 文档中 `[[Chat#OpenAI API 兼容性…]]` 指向**本页自身**的小节；同一句里的 `[[Chat|Spring AI OpenAI]]` 才指向 OpenAI。不要仅因别名含 OpenAI 就误投到 OpenAI Chat。
5. 仍无法判断时，读取该文档 frontmatter 的 `source` 源页，根据英文链接文字或表格行找到 href，再与候选目标文档的 `source` frontmatter 对应。

确定目标后，把组内每一篇文档改名为 `<父目录名> <原名>.md`，同步修改全库 wikilink、`sortspec.md` 和 `.obsidian/workspace.json`；最后用 `--check` 复查，并校验所有链接目标文件存在、标题/块锚点存在。已有旧别名（例如某篇文档已临时改用别的名称）也要一并归一到最终文件名。

```powershell
$py = '<load_workspace_dependencies 返回的 python.exe>'
$skill = Join-Path $env:USERPROFILE '.dsh\skills\obsidian-doc-bilingual'
$names = Join-Path $skill 'scripts\unique_note_names.py'
& $py $names --vault (Get-Location).Path --check --show-links
& $py $names --vault (Get-Location).Path --target '<目标笔记相对路径>.md'
```

## 执行流程

### 1. 预检

- 先运行 `scripts/unique_note_names.py --vault <vault> --target <target>`，把输出的 `TARGET: ...` 作为最终 `target`；后续读取、取图片名、写入均用它。若脚本退出码为 2（已有同名组），先按“同名文档与命名唯一性”修复并重新预检。
- 读取最终 `target`（若存在）：非空且 `overwrite` 不为真时，用 `ask_user_question` 询问“覆盖 / 追加 / 换路径”，不要静默覆盖。
- 确认最终 `target` 父目录存在，否则创建。
- 确认源文档可访问；本地文件先用 read 打开。

### 2. 抓取正文

- URL：调用 `web_fetch`（DeepSeek 网页抓取接口）获取页面。失败时重试一次，仍失败则报告 HTTP 状态与 URL 并停止。
- 本地文件：用 read 读取。
- 从返回内容中**只保留正文**：页面 H1 到正文结束。删除站点导航、面包屑、搜索框、版本选择器、语言切换、页脚、版权与社交链接、“Edit this Page”等外壳。
- 记录：页面 H1 标题、来源 URL、产品/版本文本（如侧栏的版本号）、正文中所有图片地址。
- 若页面主体不是英文，仍以该语言为“原文”，中文为译文，并在 frontmatter 的 `source_lang` 标注。

### 3. 图片落盘

正文中的图片链接是相对路径（如 `../../_images/session/foo.png`），必须转成笔记内的本地图片：

1. 以 `source` 的 URL 为基准解析为绝对地址。
2. 按正文出现顺序编号：`<目标文件名> 01.<ext>`、`02.<ext>`…… 文件名保留目标笔记原名（可含空格）。
3. 用 Python 脚本下载（**不要**用 `web_fetch` 保存二进制），解释器用 DSH 自带 Python（`load_workspace_dependencies` 返回的 `python` 路径），不要依赖 PATH 里的 `python`。
4. 已存在且大小非 0 的同名文件可直接复用；仍要抽查尺寸/内容是否与当前页面一致。
5. SVG 原样保存为 `.svg`（Obsidian 可直接渲染）。若 `assets` 中已存在同一图片此前的位图版本（如从 SVG 转码、页面截图）且内容一致，可直接复用，不要为统一格式重复下载或转码。
6. 引用写成带尖括号的标准 Markdown（路径含空格）：`![alt](<assets/文件名 01.png>)`。
7. 下载失败（403/404/超时）时保留原始绝对 URL 并在汇报中列出，不要留空链接。

可用 `scripts/fetch_assets.py` 批量完成第 1–2 步（仅支持 URL 源；本地文件请手动复制图片）。脚本默认读取 `config.json` 的图片过滤规则，`--dry-run` 只打印映射，`--include/--exclude` 可临时覆盖：

```powershell
$py = '<load_workspace_dependencies 返回的 python.exe>'
$fetcher = '.dsh\skills\obsidian-doc-bilingual\scripts\fetch_assets.py'
& $py $fetcher --source-url $source --target $target --dry-run
& $py $fetcher --source-url $source --target $target
```

图片抓取规则是通用的：优先只取 `<main>` / `<article>` 正文里的 `<img>` 与 `<source srcset>`，支持 `data-src` 等懒加载属性；`config.json` 里的 `assets.include`（Spring 预设为 `_images/`）和 `assets.exclude`（`/_/img/`）用来排除 logo 等站点装饰。

### 4. 中英对照排版

默认 `layout: zh-fold`（中文为主 + 折叠英文）；只有用户明确要求“逐段交错”时才用 `layout: interleaved`。同一 vault 内保持同一版式。

#### 4.1 `zh-fold`（默认）

- **frontmatter**：

  ```yaml
  ---
  title: <中文标题>
  source: <源 URL>
  source_title: <页面 H1>
  project: <config.json 的 project>
  version: <页面版本，未知则省略>
  layout: zh-fold
  link_mode: auto
  translated_at: <YYYY-MM-DD>
  ---
  ```

- **标题**：H1 写 `# 中文标题（English Title）`，H2 写 `## 中文（English）`。中文在前，英文在括号内。
- **阅读约定**：H1 之后放一行：

  ```markdown
  > 阅读约定：正文以中文为主；每段之后的折叠块「英文原文」为对应英文原文，点击展开即可核对；表格、列表按整块折叠；代码保持原样。
  ```

- **段落**：中文段落，空行，然后折叠英文原文：

  ```markdown
  中文段落。

  > [!quote]- 英文原文
  > English paragraph.
  ```

- **列表**：中文列表整块在前；英文列表整体放进一个折叠块，块内每条以 `> - ` 开头、条目之间用 `>` 空行分隔：

  ```markdown
  - 中文条目一。

  - 中文条目二。

  > [!quote]- 英文原文
  > - English item one.
  >
  > - English item two.
  ```

- **表格**：中文表格在前（单元格只写中文，代码标识符保留英文）；英文表格整块折叠在后，折叠内每行以 `> |` 开头：

  ```markdown
  | 键 | 用途 |
  | --- | --- |
  | `CODE` | 中文说明。 |

  > [!quote]- 英文原文
  > | Key | Purpose |
  > | --- | --- |
  > | `CODE` | English description. |
  ```

  原表左上角为空时保持空表头。折叠块内与折叠块外的表格列数必须一致。
- **表格内的标题链接必须显示别名**：只要 wikilink 指向标题锚点，即使在表格里也始终写别名，分隔符用 `\|`。否则 Obsidian 预览会把目标笔记名和标题串成链接文字（常见为 `笔记名 > 标题`），冗长并会撑宽表格。中文主表取中文标题，英文折叠表取英文原标题；详见 5.2。
- **短引导句**：如“各自单独使用时：”“在每次模型调用时，memory advisor 会：”，并入其后的列表/表格所在的英文折叠块，作为折叠块第一行，不单独建折叠块。
- **代码块**：只出现一次、原样保留（注释也不改），不翻译，也不重复进折叠块。
- **提示框**：中文提示框在前（`> [!note] 说明` / `> [!warning] 注意`），英文原文用紧随其后的 `> [!quote]- 英文原文` 折叠块。
- **外链双语成对**：同一个跨文档或同页引用，必须在**中文正文和英文原文折叠块里各出现一次**；中文用中文链接文字，英文用英文链接文字。只在一侧加链接视为不合格（表格、列表同样适用）。
- **图片**：`![中文 alt](<assets/...>)`，下一行图注 `*图 N — 中文说明（English caption）*`。
- **页脚**：`**来源**：[标题](URL) · 版本 · 译于 YYYY-MM-DD`。

#### 4.2 `interleaved`（逐段交错，旧版）

仅当用户明确要求时使用：

- 英文段落 + 紧随其后的 `>` 中文引用块；
- 列表条目内嵌缩进的子引用块译文（`- ` 用 2 空格，`1. ` 用 3 空格）；
- 表格单元格内“英文 `<br>` 中文”。

#### 4.3 其他版式

左右双栏、分节整块、中英双笔记分离也可行，但需要用户明确选择；若采用，把版式记录到 frontmatter 的 `layout`，不要与 `zh-fold` 混用。

### 5. 链接处理

默认 `link_mode: auto`：**按目标笔记当前是否已有内容**决定链接形式。`auto` 只在生成时判断；但每次翻译结束都会自动跑一次**全库链接维护**（见 5.6），把其它文档中指向新笔记的外链一并改掉，所以不需要记住谁引用了它。

**命名唯一性**：所有本地 wikilink 都使用目标笔记的唯一文件名（预检和最终 `--check` 保证）。`relink_vault.py` 用目标文件名生成 `[[笔记]]`，所以目标按规则改名后，新链接会自动使用父目录前缀名。relink 若发现全库仍有同名翻译笔记，会在 warnings 输出 `duplicate note name ...`，此时先修复同名组再重跑。

1. 先把源站相对链接解析成 vault 内目标笔记（`concepts.html` → 同目录 `Concepts.md`，`../tools/xxx.html` → `Reference/Tool Calling/Xxx.md`）。
2. `auto` 判定：
   - **目标笔记不存在或为空**（0 字节或只有 frontmatter）→ 写**源站绝对 URL + 原锚点**，例如
     ```markdown
     [turn](https://docs.spring.io/spring-ai/reference/api/session/concepts.html#session-concepts-turn)
     ```
     空笔记没有标题可锚定，本地深链必然只到文档顶部；外链能立刻落到原文小节。
   - **目标笔记已翻译（有正文）** → 写**本地深链**，按源锚点的类型分两种：
     - **标题锚点**：源锚点是 `<h1>–<h6 id="...">`，或含标题的 `<section id="...">` / 章节容器。标题取目标笔记里的实际文字（含中文），例如
       ```markdown
       [[Concepts#轮次（Turn）|turn]]
       ```
       本 vault 已开启 `alwaysUpdateLinks`，改标题时链接会自动更新。**标题锚点位于表格单元格内时，无论原链接文字是否与标题相同，都必须保留别名，并把分隔符写成 `\|`**，例如 `[[Concepts#轮次（Turn）\|轮次]]`、`[[Page#工具调用限制（Tool Call Limits）\|工具调用限制]]`。不要把表格内的标题链接简写成无别名的 `[[笔记#标题]]`。
     - **块锚点**：源锚点是非标题 DOM id，例如图片/SVG 图、表格、提示框、段落、列表、代码块上的 `id`。`relink_vault.py` 抓源页定位该 id 对应元素，用元素的英文文本（图用 `<title>`、`alt` 或图注）在目标笔记的英文原文里找到对应块，在**中文主块**补上 `^<源锚点>`，再写
       ```markdown
       [[Model Context Protocol#^mcp-architecture|示意图]]
       ```
       块 ID 的写法：图片紧跟在图片行末尾（`![...](<...>) ^mcp-architecture`）；段落/标题写在中文行末尾；表格、提示框、列表、代码块独立成行，前后各留一个空行。例如表格：
       ```markdown
       | 键 | 用途 |
       | --- | --- |
       | `CODE` | 中文说明。 |

       ^output-formats

       > [!quote]- 英文原文
       > | Key | Purpose |
       > | --- | --- |
       > | `CODE` | English description. |
       ```
       目标块已有块 ID 时直接复用（即使 ID 与源锚点不同）；笔记里已有同名 `^原锚点` 时也会复用，不会再抓源页，也不会重复添加。块 ID 只允许字母、数字和 `-`，源锚点里的其他字符会替换成 `-`。
3. `link_mode: source`：全部写源站绝对 URL（保留锚点），适合原文优先、暂不维护本地深链。
4. `link_mode: local`：全部写本地标题/块锚点；目标尚未翻译时也照写，接受暂时只到文档。
5. 源链接本身没有锚点（如 `event-filter.html`）时只链到页面，不要臆造锚点。
6. **链接维护（relink，全库自动）**：每次翻译结束都跑一次**整个 vault** 的扫描，而不是只改当前文档。这样目标笔记 B 翻译完成时，引用 B 的旧文档 A、C、D 会被一起改写，用户不需要知道上游是谁。
   - 脚本：`scripts/relink_vault.py`。
   - 扫描所有 `.md` 中的**任意** `http(s)` 外链（跳过代码块、图片和 `**来源**` 行）；只改写 base 命中某篇笔记 frontmatter `source` 的链接——不绑定域名，任何文档站都适用。
   - 目标不存在或为空则跳过。
   - 有锚点时抓源页判断锚点类型：标题锚点用 `锚点 id → 英文标题` 找到目标笔记中的实际标题（如 `session-concepts-turn → Turn → ## 轮次（Turn）`），英文在前的 `## Turn（轮次）` 也支持；非标题 DOM id 则按上面的块锚点规则匹配英文文本/图注，并在目标笔记的中文主块补 `^源锚点`。
   - 改写成 `[[笔记#标题|原链接文字]]` 或 `[[笔记#^块ID|原链接文字]]`；**表格单元格内别名分隔符写成 `\|`**（`[[笔记#标题\|文字]]` / `[[笔记#^块ID\|文字]]`），避免 `|` 破坏表格。
   - 除改写外链外，脚本还会扫描**表格行中已存在的本地标题锚点 wikilink**；若缺少别名，会直接补上并报告 `Aliased N table heading link(s).`。中文主表取中英双语标题中全角括号前的中文部分，英文原文折叠表取全角括号内的英文部分；没有中英双语的标题则用标题原文。补写时同样使用 `\|`。只补“表格内的标题锚点”，不会给纯笔记链接、块锚点、已有别名或代码中的示例加别名。
   - 输出新增块 ID 数、链接改动条数、补写的表内标题别名数与未匹配锚点；未匹配的保留外链并列入警告，不臆造目标。

   ```powershell
   $py = '<load_workspace_dependencies 返回的 python.exe>'
   $skill = Join-Path $env:USERPROFILE '.dsh\skills\obsidian-doc-bilingual'
   $relink = Join-Path $skill 'scripts\relink_vault.py'
   & $py $relink --vault (Get-Location).Path --dry-run
   & $py $relink --vault (Get-Location).Path
   ```

   `--dry-run` 只预览不写入（包括新增的 `^块ID` 和补写的表内标题别名）；TLS 证书异常时加 `--insecure`。`link_mode: source` 时跳过本步。relink 不只是改链接：它会往被引用的目标笔记里补写 `^块ID`，只写中文主块，已有块 ID 不重复写；也会给既有的表格内标题锚点链接补别名。
7. 已是本地 wikilink 的链接、图片链接、指向空笔记的链接不要改写成外链或其他目标；唯一例外是按上述规则给表格内缺别名的标题锚点补别名。
8. relink 只改写**已经存在**的链接（包括给已有的表内标题锚点链接补别名），不会补出缺失的一侧；中英文链接成对由排版规则和校验清单保证。

### 6. 写入与校验

写入后逐项检查，全部通过再交付：

1. 代码围栏成对（``` 数量为偶数）；折叠块内外的表格列数一致（校验折叠块内表格前先去掉 `> `）。
2. 每个中文段落、列表、表格之后都有 `> [!quote]- 英文原文` 折叠块；短引导句已并入后续块，没有孤立碎块。
3. 折叠块内每一行都以 `> ` 开头，列表和表格能正常渲染。
4. 图片链接指向真实存在、非空的文件。
5. 无残留站点导航、cookie 文案、页脚样板。
6. 代码块中的类名、方法名、常量未被翻译；跨文档链接符合 `link_mode`：空目标为源站锚点 URL；已翻译目标按源锚点类型写 `[[笔记#标题|文字]]` 或 `[[笔记#^块ID|文字]]`。不把非标题锚点硬套成标题，也不臆造源链接没有的锚点。
7. 同一跨文档/同页引用在中英文两侧都有链接（表格、折叠块同样适用）；只有一侧有链接的，补上另一侧；表格单元格内别名竖线写成 `\|`（`[[笔记#标题\|文字]]`、`[[笔记#^块ID\|文字]]`）。
8. 块锚点：新增的 `^块ID` 在目标笔记中唯一，位置正确（图片/段落写块末尾，表格/提示框/列表/代码块独立成行且前后空行），`[[...#^ID]]` 能在目标笔记中找到对应 `^ID`；再次运行 `--dry-run` 应显示 `No links to relink.`。
9. 表格内标题锚点：所有表格行（包括 `> |` 英文折叠表）中的 `[[笔记#标题…]]` 都必须显示别名，并使用 `\|`；中文主表用中文标题，英文折叠表用英文原标题。无别名的 `[[笔记#标题]]` 在表格内视为待修复；整篇笔记链接不要求补别名。修复后再次运行 `--dry-run`，应只显示 `No links to relink.`，不再报告 `Aliased … table heading link(s).`。
10. 命名唯一性：运行 `scripts/unique_note_names.py --vault <vault> --check` 必须输出 `No duplicate translated note names.` 且退出码为 0；同一文件名不再对应多篇翻译文档，指向它们的 wikilink 均使用唯一文件名。若刚新增的笔记与已有笔记同名，先按“同名文档与命名唯一性”规则改名并更新所有链接，再交付。

### 7. 全库链接维护（每次必跑）

写完并校验目标笔记后，执行 5.6 的脚本（`link_mode: source` 除外）。这是“A 文档不需要手动维护”的关键：B 翻译完成时，引用 B 的所有外链会被一次扫描改掉，非标题锚点也会自动在 B 的目标块上补 `^块ID`，表内已有的无别名标题锚点链接也会被补上别名。把脚本输出（新增块 ID 数、链接改动条数、补写的表内标题别名数、未匹配锚点）纳入汇报。

若 relink 报告 `duplicate note name`，先按“同名文档与命名唯一性”修复再重跑；relink 不会替同名组猜测旧的 `[[Chat]]` 指哪一篇。

### 8. 汇报

给出：目标笔记链接、图片数量与目录、翻译段落数、新增块 ID 数、链接改动条数与补写的表内标题别名数、未能下载/映射的链接清单、版本与抓取时间。

## 术语表

| 英文 | 中文 | 备注 |
| --- | --- | --- |
| session | 会话 | `SessionService` 等标识符保留原文 |
| turn | 轮次 | 首次出现可写“一‘轮’（turn）” |
| advisor | advisor | 不译；`SessionMemoryAdvisor` 等保留 |
| compaction | 压缩 | |
| recall | 召回 | |
| view / active view | 视图 / 活动视图 | |
| prompt | 提示词 | |
| tool-calling loop | 工具调用循环 | |
| tool call / tool result | 工具调用 / 工具结果 | |
| event filter / message filter | 事件过滤器 / 消息过滤器 | 类名 `EventFilter` 保留 |
| repository | 存储库 | |
| streaming / chunk | 流式 / 数据块（chunk） | |
| thread | 线程 | |
| harness | 编排框架、承载层 | 按语境选择 |
| wire (a session into) | 接入 | |

未列出的技术名词：优先保留英文，第一次出现可在括号内补中文。

## 适用范围与限制

- **通用**：一页一篇、服务端渲染、锚点带 `id` 的静态文档站；链接改写不依赖域名，图片脚本按正文容器与过滤规则工作。
- **锚点支持**：标题锚点（`<h1>–<h6 id="...">`，或含标题的 `<section id="...">`）映射为标题链接；非标题 DOM id（图片/SVG 图、表格、提示框、段落、列表、代码块等）映射为块链接，脚本会自动在目标中文主块补 `^源锚点`。若源页上找不到该 id，或笔记里匹配不到对应英文块，则保留外链并警告——可以在目标块手动加 `^原锚点` 再运行 relink，脚本会直接复用这个块 ID。没有 id 的站点只能做页面级链接。
- **JS 渲染站点**：`web_fetch` 能读渲染后的正文，但脚本抓的是原始 HTML；如正文由前端渲染，脚本会找不到图片/锚点，需要先保存渲染后的 HTML。
- **目标语言**：当前模板是「英文 → 中文」；换其他目标语言需要改版式文案与术语表。

## 失败处理

- **正文抓取为空或只有导航**：改用源站的 `.adoc` / GitHub raw 版本（页面通常有 “Edit this Page” 链接），再整理。
- **图片需要登录或 403**：保留绝对 URL，汇报中标注。
- **目标文件正在被编辑**：不要覆盖，改为写入 `<target>.new.md` 并提示用户合并。
- **页面包含交互组件/视频**：用一句中文说明替代，并保留原始链接。
- **TLS 证书失败**：抓取脚本加 `--insecure`（仅用于可信站点）。
- **非标题锚点无法本地化**：脚本警告 `block anchor not matched` / `anchor not found` 时保留外链。若源页仍有该非标题 id，检查目标笔记是否保留了对应的英文原文、图注或 `alt`；也可以直接在目标块上手工加 `^原锚点`（表格/提示框/列表/代码块独立成行且前后空行，图片/段落可写行尾），再运行 relink 即可复用。
- **Python 解释器**：始终用 `load_workspace_dependencies` 返回的路径，不要依赖 PATH 里的 `python`。
- **同名笔记冲突**：预检脚本若报告已有同名组，不要直接写入或只改其中一篇；先按“同名文档与命名唯一性”逐条判定并修复，再运行 `--check` 确认退出码为 0。

## 全库链接维护（独立调用）

用户说“运行链接维护 / relink / 更新引用”，且没有给出 source 与 target 时，不要追问文档，直接执行：

```powershell
$py = '<load_workspace_dependencies 返回的 python.exe>'
$skill = Join-Path $env:USERPROFILE '.dsh\skills\obsidian-doc-bilingual'
$relink = Join-Path $skill 'scripts\relink_vault.py'
& $py $relink --vault (Get-Location).Path --dry-run
& $py $relink --vault (Get-Location).Path
```

它会扫描全库、改写所有指向已翻译笔记的外链（不限域名），为非标题锚点在目标笔记中补 `^块ID`，并给表格内已有的标题锚点链接补别名；`--dry-run` 先看会改哪些。汇报新增块 ID 数、链接改动条数、补写的表内标题别名数与未匹配锚点。

## 同名文档检查（独立调用）

用户说“检查同名文档 / 文档重名 / 链接歧义”且没有给出 source 与 target 时，不要追问文档，直接执行：

```powershell
$py = '<load_workspace_dependencies 返回的 python.exe>'
$skill = Join-Path $env:USERPROFILE '.dsh\skills\obsidian-doc-bilingual'
$names = Join-Path $skill 'scripts\unique_note_names.py'
& $py $names --vault (Get-Location).Path --check --show-links
```

`--check` 只报告同名翻译文档，`--show-links` 同时列出所有仍使用歧义短名的 wikilink。修复已有同名组时按“同名文档与命名唯一性”逐组判定每个旧链接的真实目标，不能盲目全局替换；新目标写入前继续用 `--target` 预先去重。

## 调用示例

```text
使用 obsidian-doc-bilingual，
源文档：https://docs.spring.io/spring-ai/reference/api/session/chat-client.html
目标文档：Reference/Session Memory/ChatClient Integration.md
```

换其他静态文档站时用法不变，只需先把 `config.json` 的 `project` 与 `assets` 过滤规则改成目标站的值（图片过滤留空数组表示不过滤）。
