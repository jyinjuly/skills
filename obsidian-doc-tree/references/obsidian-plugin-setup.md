# 在 Obsidian 中使用生成的骨架

生成器只写 Markdown 文件。要在 Obsidian 界面里得到“目录本身像文档”“文件和文件夹按指定顺序展示”，目标仓库需要安装并启用相应社区插件；skill **不会安装、启用或修改插件设置**。本 vault 已在 `.obsidian/` 中自带这些设置，新的空仓库需用户自行安装或克隆现有配置。

## 目录自身也是文档：Folder notes

生成的结构符合 **Folder notes** 的 inside-folder 模式：

- 存储位置：文件夹内部（`storageLocation: insideFolder`）
- 名称模板：`{{folder_name}}`（`folderNoteName`）
- 建议隐藏同名文件夹笔记：`hideFolderNote: true`

因此 `Core Features/ChatClient/` 同时有子页面和 `Core Features/ChatClient/ChatClient.md`；后者为 0 字节，代表目录自身。只有子节点、没有独立页面链接的纯分组目录（例如顶层 `Core Features/`）不会凭空生成这样的文件。插件在侧栏是否把文件夹显示为可点击文档取决于其设置，但文件布局不变。

## 自定义排序：Custom File Explorer sorting

排序文件格式面向 **Custom File Explorer sorting / custom-sort**（本 vault 使用的版本为 3.2.0）：

- 文件名固定为 `sortspec.md`（源码常量同时接受 `sortspec.md.md`，本 skill 只用规范的 `sortspec.md`）。
- YAML frontmatter 的 `sorting-spec` 必须是**多行字符串**，而不是 YAML 列表。插件读取 frontmatter 的值后按换行拆分规则。
- 本 skill 只生成原始精确名称，不生成 `<`、`>` 优先级、通配符 `...`、`target-folder:` 等高级语法。普通名称的先后顺序就是侧栏顺序。
- 根目录可以有 `sortspec.md`；每个有 **≥2 个可见子项** 的目录也有，**只有 0 或 1 个可见子项的目录除外**。
- 清单只列该目录的可见子目录与笔记基名（不含 `.md`）。**不包含 `sortspec` 自身，也不包含隐藏的同名文件夹笔记。**
- 插件在目标仓库中应启用且未 suspended；若状态栏显示 `Custom sort:OFF`，需要在插件界面/命令面板中启用 `sort on`。设置可在一次配置好后复制到其他仓库，但本 skill 不自动操作。

一个正确的根目录文件示例：

```yaml
---
sorting-spec: |-
  Overview
  Get Started
  Core Features
---
```

文件只列 `Overview`、`Get Started`、`Core Features` 等实际条目，写到最后一个真实子项后立即以 `---` 结束；`sortspec` 自身不能出现在清单里。

## 并发编辑提醒

Obsidian 若正打开目标仓库，尤其是正打开待重写的 `sortspec.md`，它的旧编辑器缓冲可能在外部脚本写入后把旧内容存回磁盘。这是本流程实际踩过的坑，不是排序文件格式问题。

- 大批生成前最稳妥：关闭该仓库窗口，或在完成后重新加载/重开仓库。
- 脚本每次写入后会回读，但旧缓冲可能稍后才回写，所以最终汇报前再看一眼实际文件；发现回退时先确认目标窗口已关闭或重新加载，再修正并复核。
- 不要把 `.obsidian/` 改只读来“解决”并发问题；那会破坏用户正常使用。
