---
name: obsidian-doc-tree
description: 只给一个文档网站 URL，就在当前 Obsidian 仓库中复刻站点的目录骨架：目录、0 字节叶子文档、既是目录又是页面的同名 folder note，以及按导航顺序生成的 custom-sort sortspec.md。适用于 Antora（如 Spring 官方文档）和其他在首屏 HTML 中完整暴露嵌套导航列表的静态文档站；不抓正文、图片或链接。用户说“给这个网址建 Obsidian 目录树 / 复刻文档结构 / 加 folder notes 和 sortspec”时使用。
---

# Obsidian 文档树脚手架

把一个文档站的**导航树**变成 Obsidian 仓库的结构骨架。核心工具是 `scripts/obsidian_doc_tree.py`，依赖 Python 3 与 `lxml`，只做结构生成，不做内容归档。

## 输入与默认行为

| 参数 | 必填 | 说明 |
| --- | --- | --- |
| `url` | 是 | 文档站入口或展示目录树的页面 URL。 |
| `--vault` | 否 | 目标 Obsidian 仓库；默认当前工作目录。 |

用户通常**只需给一个 URL**。若当前目录含 `.obsidian/`，不要再问目标位置，直接生成。只有当前目录不是仓库且用户也没指定位置时，才问要写入哪个 Obsidian 仓库。不要把目标仓库的现有文件当作可随意覆盖的空白仓库。

固定约定（脚本已实现，不要手工偏离）：

1. **有子节点的导航节点 → 目录。**
2. **叶子导航节点 → 父目录下的 `<标题>.md`，0 字节。**
3. **有子节点、同时自身链接到文档页的节点 → 同名文件夹笔记**  
   `<目录>/<同名>.md`，0 字节。这符合 Folder notes 插件的 inside-folder + `{{folder_name}}` 模式。
4. **不写任何正文、frontmatter、链接或附件**；只读网页导航。生成的叶子与文件夹笔记必须是 0 字节。
5. **`sortspec.md` 只包含 YAML 属性 `sorting-spec`**，值按导航顺序列出该目录的全部直接可见子项：
   - 目录项写目录名，叶子项写去掉 `.md` 的笔记名；
   - 同时是页面的目录只写其目录名一次，**不**把隐藏的同名文件夹笔记列进去；
   - **绝不把 `sortspec` / `sortspec.md` 自己列为排序项**；
   - 目录（含根目录）有 **至少两个可见子项** 才需要 `sortspec.md`；只有 0 或 1 个可见子项的目录不创建；
   - 例如：

   ```yaml
   ---
   sorting-spec: |-
     Child One
     Child Two
   ---
   ```

6. 文件名与排序项必须一致。标题里的 Windows 禁用字符 `< > : " / \ | ? *` 用对应全角字符替代；重名或超长名由脚本确定性处理，并在结果中报告替换项。

## 怎么运行

脚本在**本 skill 目录**的 `scripts/obsidian_doc_tree.py`。用 `load_workspace_dependencies` 返回的、带 `lxml` 的 DSH 自带 Python，不要假定 PATH 里的 Python 可用。

```powershell
$py = '<load_workspace_dependencies 返回的 python.exe>'
$tool = '<本 skill 目录>\scripts\obsidian_doc_tree.py'

# 可选：先只读预演，查看识别到的导航类型与将创建的数量
& $py $tool 'https://docs.spring.io/spring-ai/reference/index.html' --dry-run

# 实际生成；当前目录是目标仓库时只需 URL
& $py $tool 'https://docs.spring.io/spring-ai/reference/index.html'
```

在其他目录运行时加 `--vault 'D:\path\to\vault'`。脚本不会创建仓库，也不会修改 `.obsidian/`。若 `--vault` 是新建目录，先在 Obsidian 中打开它使其具有 `.obsidian/`，否则脚本会拒绝写入并说明原因。

常用选项：

- `--dry-run`：只抓取、解析、检查冲突和报告计划，不写磁盘。
- `--json`：给程序读的精简结果，包括 `counts`、`created`、`warnings`、`exempt_dirs`。
- `--overwrite-sortspec`：**仅当用户明确要重生成排序文件时**使用；只重写已有 `sortspec.md`，仍绝不覆盖非空文档。
- `--adapter antora|generic-list|auto`（默认 `auto`）与 `--timeout`。
- `--nav-xpath '…'`：自动提取失败或选错导航时的通用列表逃生口，详见 `references/navigation-patterns.md`。

退出码：`0` 成功且回读校验通过；`2` 有冲突（此时**不会写入任何文件**）；`1` 网络、导航识别或权限等错误。

## 执行后的检查与汇报

1. 脚本成功时会自行回读：确认每个生成的文档仍为 0 字节、每个排序文件与计划逐字节一致。若有异常会非零退出。
2. 再核对退出码与 `Warnings`。重点汇报替换过的文件名、被保留的非托管文件、以及哪些目录因只有一个可见子项没有 `sortspec.md`。
3. **Obsidian 打开时的并发注意**：若目标仓库已打开，先让用户关闭该仓库窗口或重新加载后再跑；尤其在根目录 `sortspec.md` 正被编辑时，Obsidian 的旧内存缓冲可能把刚写入的版本回写覆盖。若事后发现文件内容回退，不要只说成功：重新核对实际字节，必要时等旧窗口关闭后修复并回读。不要改 `.obsidian` 来绕过。
4. 生成器不会写 `sortspec` 自引用，所以排序项数量应等于实际可见子项数量；不要手工把自身补回。

## 失败时怎么办

- **冲突（退出码 2）**：列出冲突路径；脚本在预检阶段就中止，原文件未动。不要删除或截断用户内容。只有用户同意刷新排序配置时才重跑并加 `--overwrite-sortspec`；文档冲突留给用户决定。
- **找不到导航（退出码 1）**：说明当前适配器不能从首屏 HTML 识别完整导航。先读 `references/navigation-patterns.md`；静态简单嵌套列表可用 `--nav-xpath`，靠 JavaScript 点击后才展开、需要登录或只渲染部分侧栏的站点不在本工具保证范围内。不要凭截图、sitemap 或猜测编造树来假装成功。
- **Antora 默认路径**：`auto` 首先识别 `nav.nav-menu > ul.nav-list` 的 `li.nav-item`、`a.nav-link`/`span.nav-text` 与嵌套 `ul.nav-list`；这是 Spring 官方文档使用的结构。通用的 `nav/aside` 嵌套 `<ul>/<ol>` 是兼容回退，使用它会给出需要核验的警告。

## 参考

- `references/navigation-patterns.md`：Antora/通用适配器的边界、XPath 调试与已知不支持的情况。
- `references/obsidian-plugin-setup.md`：让生成的 `sortspec.md` 与文件夹笔记在 Obsidian 中按预期工作的插件设置；本 skill 不安装、不修改插件。
- `tests/test_obsidian_doc_tree.py`：离线回归测试。改脚本后运行：
  `python -m unittest discover -s <本 skill 目录>/tests -p 'test_*.py' -v`
