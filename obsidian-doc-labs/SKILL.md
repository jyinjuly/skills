---
name: obsidian-doc-labs
description: 把一个已有 Obsidian 文档仓库转换成可编译、可运行的 Maven 多模块 Spring Boot 实验代码仓库 labs：目录树镜像文档结构，叶子模块和混合模块的直属文档分别生成可运行的 @SpringBootTest 测试类、启动类和 Obsidian 文档链接。当用户说“用 obsidian-doc-labs / 从这本 Obsidian 文档仓库创建 labs / 把文档目录做成 Maven 父子工程和测试类”时使用。必填参数：vault、base-package（例如 com.tengeer.springai）；可选 output、vault-name、各版本号和映射覆盖。
---

# Obsidian 文档 → labs 代码仓库

把一个已有 Obsidian 文档仓库转换成 Maven 多模块 Spring Boot 实验工程。
核心工具是 `scripts/obsidian_doc_labs.py`，只依赖 Python 标准库，不抓网页、不翻译、不修改原文档或 `.obsidian/`。

本 skill 记录的是已经在 Spring AI 2.1.1 文档仓库上完整走通并经 Maven 全量测试验证的最终方案。**不要重新采用已被淘汰的中间方案**（见下文“不能踩的坑”）。

## 输入参数

| 参数 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- |
| `--vault` | 否 | 当前目录 | 已有 Obsidian 文档仓库根目录，必须含 `.obsidian/`。 |
| `--base-package` | **是** | 无 | Java 基础包名，同时默认作为 Maven `groupId`。例如 `com.tengeer.springai`。**每次调用由用户输入，不要硬编码到脚本。** |
| `--group-id` | 否 | 等于 `--base-package` | 需要单独设置 Maven `groupId` 时才传。 |
| `--output` | 否 | `labs`（vault 内） | 新代码仓库目录；必须是不存在的新目录。 |
| `--vault-name` | 否 | vault 目录名 | Obsidian advanced-URI 的 `vault` 参数；通常等于实际 Obsidian vault 名称。Spring AI 仓库用 `spring-ai-2.1.1`。 |
| `--boot-version` | 否 | `4.2.0` | `spring-boot-starter-parent` 版本。 |
| `--spring-ai-version` | 否 | `2.1.1` | `spring-ai-bom` 与根 POM 描述版本。应从文档/仓库确认，不要混用 2.1.0。 |
| `--java-version` | 否 | `21` | Java 版本。Spring AI 2.1.x 最低 17，本方案使用 21。 |
| `--lombok-version` | 否 | `1.18.36` | 根 POM 的 Lombok 版本。 |
| `--fastjson-version` | 否 | `1.2.83` | 根 POM 的 fastjson 版本。 |
| `--project-version` | 否 | `0.0.1-SNAPSHOT` | Maven 项目版本。 |
| `--slug-map` | 否 | 内置 Spring AI 映射 | 可选 JSON：`{"目录显示名":"kebab-artifact-id"}`，扩展或覆盖映射。 |
| `--dry-run` / `--json` | 否 | 关 | 只读预演 / 输出机器可读计划。 |

用户已给出 base package 时直接用；缺少时先问清。不要用脚本中的示例包名替用户决定。

## 运行

用 `load_workspace_dependencies` 返回的 DSH 自带 Python（不要依赖 PATH 里的 `python`）。以下路径中的 `<skill>` 指本 skill 目录，通常为 `%USERPROFILE%\.dsh\skills\obsidian-doc-labs`。

```powershell
$py = '<load_workspace_dependencies 返回的 python.exe>'
$tool = '<skill>\scripts\obsidian_doc_labs.py'
$vault = 'C:\Users\tengeer\Desktop\spring-ai\spring-ai-2.1.1'

# 先只读检查计划
& $py $tool --vault $vault --base-package com.tengeer.springai `
    --vault-name spring-ai-2.1.1 --dry-run --json

# 生成（默认写到 $vault\labs）
& $py $tool --vault $vault --base-package com.tengeer.springai `
    --vault-name spring-ai-2.1.1
```

退出码 `0` 成功；`1` 表示参数错误、目标已存在、命名冲突或路径过长。目标目录存在时**绝不覆盖**。脚本先完整规划，写入后再回读校验；写入异常只清理本次创建的目录。

## 一、扫描规则

1. 递归读取 vault 的**非隐藏内容目录**，排除任何层级的 `.git`、`.obsidian`、隐藏目录、`assets`、`target` 和输出目录 `labs`。
2. 每个内容目录的**直属 `.md`** 是文档；`sortspec.md` 不是文档。`assets/` 不是内容目录、不生成模块。注意有些资源文件夹可能为空，仍要排除。
3. **Folder note 不特殊**：`Overview/Overview.md` 一类同名笔记就是 `Overview` 目录的直属文档，和其他直属文档一样映射到对应测试类/测试容器；不要为它建额外模块。
4. vault 根下的直属 Markdown（除根 `sortspec.md`）不支持，脚本报错；根 `labs` 是纯父 POM，没有业务测试。
5. 目录排序取 Obsidian custom-sort 的 `sortspec.md`：读 `sorting-spec: |-` 下的缩进行，只保留确实存在的直属子目录，未列出的按名称追加。Maven `<modules>`、根模块顺序与文档导航顺序一致。测试类字典序不重要，类文件名由文档名决定。
6. 根目录和每层空 `assets` 不会进入 labs；原始 `.md` 内容、frontmatter、图片一律不改。

## 二、目录、artifactId、包名、类名

### 目录名 = artifactId = kebab-case

原始文档目录名转 kebab-case，转换表内置在脚本 `DEFAULT_SLUGS`，实际项目也保持一致：

| 原目录 | 产物目录 / artifactId |
| --- | --- |
| `Core Features` | `core-features` |
| `ChatClient` | `chat-client` |
| `MCP Client` | `mcp-client` |
| `Google GenAI` | `google-genai` |
| `OpenAI` | `openai` |
| `OpenAI-Compatible Endpoints` | `openai-compatible-endpoints` |
| `jitLLM (Community)` | `jitllm-community` |
| `Retrieval Augmented Generation` | `retrieval-augmented-generation` |

所有 44 个 Spring AI 2.1.1 原始目录的映射已内置。新目录由 `fallback_kebab` 自动转换；遇到品牌/缩写或 artifactId 冲突时，用 `--slug-map` 显式修正，不要接受错误拼写。**同 groupId 下所有 artifactId 必须全局唯一**（不只同层唯一）。

### Java 包名

- `com.tengeer.springai` 是可变基础包，由 `--base-package` 传入。
- 包名 = 基础包 + 相对模块路径，每个 kebab 段**去掉连字符并全小写**。
- 例：`Core Features/ChatClient` → `com.tengeer.springai.corefeatures.chatclient`。
- 例：`Integrations/Model Providers/Google GenAI` → `com.tengeer.springai.integrations.modelproviders.googlegenai`。
- 9 个合成的 `*-tests` 容器**沿用父目录的包名**，不把 `tests` 加入包名。例：`Core Features` 的直属测试在 `core-features-tests` 的 jar 里，但包仍是 `com.tengeer.springai.corefeatures`。
- 启动类和测试类都遵循自己所在模块的包；启动类必须在同模块包或测试包的上层包，才能被 `@SpringBootTest` 自动发现。

### 测试类名

文档标题去扩展名后：按连续字母数字分词 → 每个词首字母大写、保留词内原有大写 → 末尾加 `Test`。

- `What is Spring AI` → `WhatIsSpringAITest`
- `AI Concepts` → `AIConceptsTest`
- `MCP 2026-07-28 Connections` → `MCP20260728ConnectionsTest`
- `Agent＜I, O＞ (Incubating)` → `AgentIOIncubatingTest`
- `Guide： Dynamic Tool Discovery` → `GuideDynamicToolDiscoveryTest`
- `jitLLM (Community)` → `JitLLMCommunityTest`

连字符、空格、括号、全角标点都去掉；保留缩写大写。若同一包内两个文档生成同名类，脚本报名称冲突，应人工约定而无静默覆盖。

## 三、Maven 结构（关键）

### 1. 有内容子目录的文档目录 = `pom` 聚合父模块

- 叶子目录（无内容子目录）→ `jar` 模块，直属文档的测试类放在该模块 `src/test/java`。
- 有子目录的目录 → 必须 `<packaging>pom</packaging>`，其 `<modules>` 聚合直接子目录。
- Maven 3.9 明确拒绝 `jar` 打包的 aggregator，也要求作为 `<parent>` 的 POM 必须是 `pom`。不要把混合目录改成 `jar` 来迁就 IDE。
- 每个模块的 `<parent>` 指向文档树中**直接上一层**的 labs 模块；顶层模块 parent 是 `labs`。`<relativePath>../pom.xml</relativePath>`。`<artifactId>` 等于自己的 kebab 目录名。

### 2. 混合目录的直属文档测试放进合成子模块 `<artifactId>-tests`

**最终方案，不要用“直接在 pom 聚合模块 src/test/java 里写测试 + 绑定 surefire”的旧方案。**

原因：

- IntelliJ 把 `packaging=pom` 当 Aggregator，不设置编译输出/测试输出目录；直接点绿色箭头会报“没有为模块 xxx 指定输出路径”。
- 手动配 Project Structure 的输出路径会被 Maven Reload 还原；`pom` 模块自身也不能作为可启动 Spring Boot 项目。
- 所以每个**既有直属文档又有内容子目录**的目录，生成一个专用 `jar` 子模块 `<父artifactId>-tests`，作为该目录直属文档的测试容器；jar 模块由 IDEA 正常识别，可点击运行。

示例：

```text
labs/core-features/
├── pom.xml                         # 纯 pom 聚合，无 src、无测试
├── core-features-tests/            # 新增 jar 测试容器
│   ├── pom.xml
│   └── src/
│       ├── main/java/.../CoreFeaturesTestsApplication.java
│       ├── main/resources/application.yml
│       └── test/java/.../MultimodalityTest.java
├── chat-client/                    # 普通叶子 jar 项目
├── memory/                         # 有子目录 → pom
│   ├── memory-tests/               # Memory 的直属文档容器
│   └── session-api/                # 叶子 jar
└── ...
```

- 容器名规则固定：`<父目录 artifactId>-tests`，目录名 = artifactId，保证全仓唯一、可读、简短。
- 容器的 parent 是父聚合模块；包名是父目录包名（不增加 `.tests`）。
- 容器自身是 `jar`，也拥有完整 Spring Boot 启动类/资源目录，以满足 `@SpringBootTest` 与“每个 Spring Boot 项目可启动”。
- 只有存在直属文档的混合目录才加 `*-tests`；纯容器聚合模块不加。合成模块追加在该父 POM `<modules>` 的最后。
- Spring AI 2.1.1 有 **9 个**这样的容器、共 **38 个**直属文档测试被放入容器；其余 **171 个**测试在 35 个原始叶子 jar 模块中。

### 3. 根 POM（最终状态）

生成结果位于 `labs/pom.xml`：

- 继承 `org.springframework.boot:spring-boot-starter-parent:<boot-version>`（4.2.0），`<relativePath/>`。
- `groupId = --group-id`（默认 base package），`artifactId=labs`，`version=project-version`，`packaging=pom`，**`<name>labs</name>`**（不是 `spring-ai-labs`）。
- `<java.version>21</java.version>`；可保留显式 compiler source/target 与 UTF-8 以复现最终工程。
- `<modules>` **只列 9 个顶层文档模块**（不是全部后代，后代由各层父 POM 聚合）：
  `overview, get-started, tutorials, core-features, model-apis, integrations, reference, upgrading, resources`（按根 sortspec）。
- `dependencyManagement` 导入 `spring-ai-bom:${spring-ai.version}`（2.1.1），并管理 Lombok、fastjson。
- **根 `<dependencies>` 集中声明，子模块不再重复**：
  - `spring-boot-starter-webmvc`（compile）：Boot 4.2 推荐，传递引入嵌入式 Tomcat；`spring-boot-starter-web` 在 4.2 已弃用。仅 `spring-boot-starter` 没有 Web 容器，会出现“启动类显示 Started 但没监听端口”。
  - `org.projectlombok:lombok`，**`<scope>provided</scope>`**。Lombok 是编译期注解处理，不能作为默认 compile/runtime 依赖传给所有模块。
  - `com.alibaba:fastjson`（本项目最终选择，继承给全部子模块；如无需要可不引入，新项目更推荐 Jackson/fastjson2）。
  - `spring-boot-starter-test`，`<scope>test</scope>`。
- 子 `jar` POM 只有 parent/artifactId/packaging，不再各自声明 webmvc 等（继承根即可，重复虽不报错但应清理）。
- Spring Boot Maven 插件若未实际启用，不要写 `spring-boot-maven-plugin` 的 pluginManagement；若要加，省略 `<version>` 让 parent 管理，**不要写 `${spring-boot.version}`**（Boot parent/BOM 没有这个属性，effective POM 会保留未解析字面量）。
- 当前脚本不生成 `.idea/`、`*.iml`。`.gitignore` 忽略 `target/`、`.idea/`、`*.iml`、IDE 杂项。

## 四、每个可运行 jar 模块的标准结构

每个 `jar` 模块（原始叶子 + 合成 `*-tests` 容器，共 44 个）必须有：

```text
src/main/java/<package path>/<App>Application.java
src/main/resources/application.yml
src/test/java/<package path>/<Doc>Test.java
```

- 启动类为 `public class`，带 `@SpringBootApplication` 与标准 `main` 调用 `SpringApplication.run(...)`；import 为 `org.springframework.boot.SpringApplication`、`org.springframework.boot.autoconfigure.SpringBootApplication`。
- 启动类名：原目录显示名转 PascalCase（保留 AI/MCP/API 等大写）+ `Application`。如 `OverviewApplication`、`OpenAIApplication`、`OpenAICompatibleEndpointsApplication`、`JitLLMCommunityApplication`。
- 合成容器：父显示名 + ` Tests` + `Application`。如 `CoreFeaturesTestsApplication`、`MemoryTestsApplication`。
- 类名过长触发缩写规则（例如 `RetrievalAugmentedGenerationTestsApplication` 44 字符会顶破 Windows 路径）→ 用父目录词首缩写 + `TestsApplication`，故 RAG 容器是 **`RAGTestsApplication`**（文件路径约239字符）。这是刻意保留。
- 每个应用只有一个 `application.yml`（不再生成 `application.properties`），内容为：

  ```yaml
  server:
    port: 8080
  spring:
    application:
      name: overview
  ```

  `spring.application.name` 等于 `<artifactId>`。`server.port` 从 **8080 开始依次加 1**，按 **Maven reactor 预序**分配：根 `sortspec` 的顶层模块顺序 → 每个聚合模块的 `<modules>` 文档顺序（合成 `*-tests` 追加在父模块末尾）→ 遇到 jar 应用即分配下一个端口。44 个 jar 应用依次得到 **8080–8123**，无重复无空缺；第一个 `overview=8080`，最后一个 `resources=8123`。完整表在 `references/spring-ai-2.1.1-ports.md`。
- 纯 `pom` 聚合模块和根 `labs` 不生成 `src/main` 或启动类。
- 启动后没有 Controller 返回 404 是正常，日志出现 `Tomcat started on port 8080 (http)` / `Started OverviewApplication` 即服务启动成功。

## 五、测试类最终模板

所有 209 个测试类都必须是**可运行**（无 `@Disabled`）的 `@SpringBootTest`，内容统一：

```java
package com.tengeer.springai.overview;

import lombok.extern.slf4j.Slf4j;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;

/**
 * 对应文档：[AI Concepts](obsidian://adv-uri?vault=spring-ai-2.1.1&filepath=Overview%2FAI%20Concepts.md)
 */
@Slf4j
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
class AIConceptsTest {

    @LocalServerPort
    private int port;

    @Test
    void contextLoads() {
        // TODO: 根据对应文档补充测试实现。
    }
}
```

要求：

- 每个类：`@Slf4j`、`@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)`，并注入 `@LocalServerPort private int port;`。`LocalServerPort` 在 Boot 4.2 的包是 `org.springframework.boot.test.web.server.LocalServerPort`。
- 方法用 `contextLoads()`（或保留用户已有的等价测试方法），不能空类；当前都是上下文加载占位，后续按文档补真实断言。
- 全部测试会真实启动对应模块的**随机端口** Tomcat（`RANDOM_PORT` 会覆盖 `application.yml` 的固定 `server.port`，所以全量测试不冲突）；44 个模块各有一个可发现的 `@SpringBootApplication`，因此不会出现“Unable to find a @SpringBootConfiguration”。
- `@SpringBootTest(RANDOM_PORT)` 必须有 Web 容器；若只有 `spring-boot-starter` 会失败。根 POM 的 `spring-boot-starter-webmvc` 供给了它。
- `lombok` 的 provided scope 对测试编译/运行可见；若使用别的 scope 或漏依赖，`@Slf4j` 编译失败。
- 类注释链接格式必须严格：

  `[文档标题](obsidian://adv-uri?vault=<vaultName>&filepath=<URL 编码的 vault 相对路径含 .md>)`

  - `filepath` 用 UTF-8 百分号编码，路径 `/` 写成 `%2F`，空格 `%20`；连 `(` `)` `,` 和全角 `＜` `＞` `：` 都编码。`&filepath=` 是查询分隔符保持原样。
  - 每个测试必须链接**它自己对应的 `.md`**。文件夹页对应同名 `.md`；不要把所有同名子目录的测试都链到父页。示例：`ToolCallingAdvisorTest` 的文档是 `Core Features/Tool Calling/ToolCallingAdvisor.md`，不是 `Tool Calling.md`。
  - 解码后的 filepath 必须在 vault 根真实存在。标题文本用文档 stem 原样。
  - Obsidian side 使用 `obsidian-advanced-uri` 插件（schema 已存在时）。不要用不稳定的 `obsidian://open?` 替代。

## 六、执行与验证清单

1. 先只读检查原 vault：确认 `.obsidian/`、目录数、直属 `.md` 数、有无未知目录/品牌需要 `--slug-map`、根直接 md。先 `--dry-run --json` 看计划。
2. 运行脚本生成。脚本会自校验：生成 XML 可解析、实际文件集合与计划一致、启动类和测试类数量与规划一致。
3. 从 labs 运行全量构建（Windows PowerShell）：

   ```powershell
   Push-Location '<vault>\labs'
   mvn -B -ntp test
   Pop-Location
   ```

   初次会下载 Boot/Lombok/fastjson/webmvc 依赖；IDE 同时索引时耗时可能从约4分钟延长到十余分钟，不要误判为卡死。成功标准：`BUILD SUCCESS`、54 reactor 行全部 `SUCCESS`、209 tests / 0 failures / 0 errors / 0 skipped。验证时可查 Surefire XML；长路径需 `\\?\` 前缀。验证后 `mvn -B -ntp -q clean` 清 `target/`（别误删用户引用的 `.idea` 配置）。

4. **Spring AI 2.1.1 基线**（用于对账）：
   - 原 vault：44 个内容目录、209 篇正文（排除 `assets/`、`sortspec.md`）、41 个 `sortspec.md`（含根）、35 个 folder note（不特殊）。
   - labs：**54 个 POM**（根 labs + 53 内容模块）；**9 个纯 pom 聚合目录**（core-features、memory、model-context-protocol、retrieval-augmented-generation、tool-calling、integrations、model-providers、model-apis、upgrading）；**44 个 jar 项目**（35 个原始叶子 + 9 个 `*-tests` 容器）。
   - **44 个启动类、44 个 `application.yml`（固定端口 8080–8123）、209 个测试类、0 个 `.iml`**。9 个容器名：`core-features-tests`, `memory-tests`, `model-context-protocol-tests`, `retrieval-augmented-generation-tests`, `tool-calling-tests`, `integrations-tests`, `model-providers-tests`, `model-apis-tests`, `upgrading-tests`。
   - 实跑：209 tests passed, 0 skipped；44 个模块的 Tomcat 随机端口启动。直接运行启动类时分别监听各自的固定端口（如 `OverviewApplication` → 8080）。
5. 不要声称 `.idea` 的绿色运行按钮已在未打开 IDE 的情况下实测；只能报告 Maven 已验证、新容器是 jar 因而 IDEA 会分配输出路径。若用户实际点击失败，清掉陈旧 `.iml` → IDEA **Reload All Maven Projects**。

## 七、不能踩的坑（均为本次实际遇到并修复）

1. **不要把测试留在 `pom` 聚合模块**：Maven 可以靠手动绑定 compiler/surefire 在 CLI 跑，但 IntelliJ 的 Aggregate 模块没有 output path，绿色按钮报错；JetBrains 也说明手动配置会被 Maven Sync 还原。最终统一用 `<slug>-tests` jar 容器。
2. **名字不是随便 `tests`**：所有模块同 groupId，必须全局唯一 artifactId；用 `<parent-artifactId>-tests`。目录名与 artifactId 保持一致，kebab-case。
3. **根 `<name>` 是 `labs`**，不是 `spring-ai-labs`。
4. **`${spring-boot.version}` 不存在**：不要手写。Boot parent 已管理版本；要配只放 `<configuration>`。`pluginManagement` 不激活插件。
5. **只加 `spring-boot-starter` 不够**：应用会启动但非 Web 进程、无端口。Boot 4.2 用 `spring-boot-starter-webmvc`（不是已弃用的 starter-web，也不是只靠 springdoc/webmvc 单模块，后者没有嵌入式 Tomcat）。放到根 POM 一次，子 POM 不重复。
6. **`@SpringBootTest` 找不到配置**：必须每个 jar 项目在自身 `src/main/java` 根包有 `@SpringBootApplication`。不要只在测试包内临时嵌套配置敷衍；标准启动类才能保证 `RANDOM_PORT` 和 IDEA 直接点主类启动都工作。
7. **`RANDOM_PORT` 必须配合 Servlet Web 环境**：`@LocalServerPort` 包是 `org.springframework.boot.test.web.server.LocalServerPort`；没有 web starter 时不能用。
8. **测试类的 Obsidian 注释别手工只改一个**：统一 URL 编码；`ToolCallingAdvisorTest` 误链父文档要修回真实文档。可验证 `unquote(filepath)` 与 `source_note` 全等。
9. **Windows MAX_PATH**：最终实际 `labs` 路径下最长普通测试源文件约250字符、编译类259字符；生成 staging 名不要比 `labs.new` 长，脚本直接写最终短路径。44字符的 RAG 启动类名改短为 `RAGTestsApplication`。验证读 Surefire XML 若 FileNotFound，用 `Path('\\\\?\\' + str(path))`。
10. **不要生成/保留陈旧 `.idea` 产物**：`.iml`（如 core-features.iml）只是旧手动标记，不是源码也不参与 Maven，发现后删它及 `.idea/modules.xml` 引用。`.gitignore` 已忽略它们；重新打开项目即可恢复模块。
11. **不要覆盖用户已有 labs**：当前 labs 可能已有用户手工改动（根 POM、测试等）；重新生成先到临时路径对比，不原地重写。脚本拒绝 existing output 是保护，不是错误。
12. **验证完清 target**，不要清用户 `.idea/workspace.xml` 等；若用户已启动 app，先让其 stop 再重跑。没有 Controller 的 404 不代表启动失败。
13. **配置文件用 YAML，端口按 reactor 预序分配**：不要退回 `.properties`，不要按目录字母序或从每个父模块重新从 8080 开始。用根 sortspec 的模块顺序深度优先遍历，只给 jar 应用编号；否则多个应用会抢同一端口。测试用 `RANDOM_PORT`，不受固定端口影响。

## 八、脚本与测试

- `scripts/obsidian_doc_labs.py`：发现目录、规划/生成所有 POM/Java/资源文件，默认参数产出上表基线。
- `tests/test_obsidian_doc_labs.py`：离线回归测试（混合父目录→合成容器、包名、注解、URL、拒绝覆盖、dry-run）。
- `references/spring-ai-2.1.1-ports.md`：Spring AI 2.1.1 44 个应用完整静态端口映射。

修改脚本后运行：

```powershell
& $py -m unittest discover -s '<skill>\tests' -p 'test_*.py' -v
```

当前 4 个回归测试通过。另可复制仅 `.md` 的真实 vault 到临时目录，用相同 `--base-package`/`--vault-name` 生成后与现有 `labs` 做 SHA-256 对比：本 skill 的脚本已对 Spring AI 2.1.1 生成物实现 **352/352 文件逐字节一致**。
