# 导航识别与适配边界

生成器只访问用户给的**一个 URL**。它读取该 URL 返回的首屏 HTML，按页面当前的顺序解析导航树；不执行 JavaScript、不登录、不跟随分页，也不从 sitemap 猜测结构。它的目标是生成骨架，不是抓取全书正文。

## 1. Antora（首选，自动识别）

识别的结构：

```html
<nav class="nav-menu">
  <ul class="nav-list">
    <li class="nav-item">
      <span class="nav-text">Group title</span>
      <ul class="nav-list">…children…</ul>
    </li>
    <li class="nav-item">
      <a class="nav-link" href="section/index.html">Page and folder</a>
      <ul class="nav-list">…children…</ul>
    </li>
    <li class="nav-item">
      <a class="nav-link" href="leaf.html">Leaf</a>
    </li>
  </ul>
</nav>
```

- `a.nav-link` 存在时节点自身是页面；如果它还有子 `ul.nav-list`，生成同名文件夹笔记。
- 只有 `span.nav-text` 和子列表的是纯分组目录，不生成文件夹笔记。
- 无子节点的节点都是叶子（包括外链叶子），生成 0 字节 Markdown。
- 最外层只含嵌套 `ul.nav-list` 的无标题 `li` 会被展开，不会多建一层。
- 链接文本用可见文本；多个相近匹配时选节点最多的菜单。

已实际验证：

- Spring AI 2.1.1 `https://docs.spring.io/spring-ai/reference/index.html`：218 个节点 → 44 个目录、174 个叶子、35 个同名文件夹笔记、41 个 `sortspec.md`；生成结果与手工构建并修正后的仓库逐字节一致。
- Spring Framework reference `https://docs.spring.io/spring-framework/reference/index.html`：成功识别 Antora 树（465 个节点）并完成只读 dry-run。

Antora 站点的导航版本通常绑在 URL 上。要生成另一个版本，就给那个版本对应的入口 URL，而不是改脚本。

## 2. `generic-list` 回退

`auto` 在没有 Antora 导航时会尝试它。它会查看 `<nav>`、`<aside>`、带 `role=navigation/tree/menu` 的容器，寻找分层的 `<ul>/<ol>` 列表。每个条目的标题来自第一个不位于嵌套子列表中的链接；有链接的子列表节点视为“页面 + 目录”。候选容器按站内链接数、层级深度及 `sidebar/menu/toc/tree` 等提示评分，并排除 `navbar/breadcrumb/footer/pagination` 等典型非导航区域。

这是一条**需要核验的兼容路径**，不是任意网站的保证。运行结果里会给出警告，务必用 `--dry-run` 检查节点数、最大深度、目录/叶子/文件夹笔记数量是否合理。常见限制：

- 用按钮 + JavaScript 懒展开的树，首屏 HTML 可能只有部分条目；工具不会点击页面，因此不能把缺失部分当成完整目录。
- 非标准 DOM（例如 VitePress 的 `div/section` 树、完全不使用列表的表格树）不会被当成分层导航。
- 侧栏若是当前章节的局部大纲，而不是全站目录，只能得到局部结构；这种情况应视为不支持，而不是悄悄生成半棵树。
- 纯文字分组标题若不在链接或标准标签中且不属于任何列表项，可能被忽略并出现在警告中。

### 用 `--nav-xpath` 指定导航根

当页面有嵌套列表，但自动评分选错容器时，可以显式指定。XPath 命中的元素可以是导航容器，也可以是直接的 `<ul>`/`<ol>`。此选项要求 HTML 是标准的嵌套列表结构。

```powershell
& $py $tool $url --vault $vault --dry-run --nav-xpath '//nav[@aria-label="Docs sidebar"]'
& $py $tool $url --vault $vault --nav-xpath '//aside[contains(@class,"docs-sidebar")]'
& $py $tool $url --vault $vault --nav-xpath '//div[@id="my-tree"]'
```

不要用“先看图再手工补树”替代提取失败：若站点不接受单 URL 自动提取，就明确告诉用户该站点当前不受支持，并保留原仓库不动。

## 3. 解析后的纯转换规则

这些规则与站点框架无关，脚本已实现并有离线测试：

- 标题仅供显示与生成文件名，不写入文档正文；文档保持 0 字节。
- 同一父节点下的名称会做跨平台净化：`< > : " / \ | ? *` 转成全角对应字符；首尾空白、尾随点、Windows 保留设备名以及超长 UTF-8 组件会安全处理；净化后同名则追加 ` (2)`、` (3)`。
- 排序项使用**净化后的真实目录名/笔记基名**，因此一定与磁盘上的项目一致。
- 目录有至少两个直接可见子项时才生成 `sortspec.md`；文件夹笔记是目录自身，不算额外可见子项，也绝不写入 `sorting-spec`。
- 已存在且非空的笔记是硬冲突；预检发现冲突时整个生成不会写入任何文件。已有排序文件与目标内容不同也需显式 `--overwrite-sortspec` 才会重写。
- 非本 skill 创建的文件、目录通常不删除、不覆盖、不列入生成的排序；它们会出现在警告中，排序时由 Obsidian/custom-sort 处理未列项。
- 重跑同一 URL 是幂等的：已存在的正确空笔记和相同排序文件计入 existing，不重复写入。
