#!/usr/bin/env python3
"""Generate a Maven/Spring Boot labs repository from an Obsidian documentation vault."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from urllib.parse import quote


NS = {"m": "http://maven.apache.org/POM/4.0.0"}
EXCLUDED_DIRS = {".git", ".obsidian", "assets", "target"}

# The names used by the Spring AI 2.1.1 vault. Keeping the product/brand
# spellings here makes the generated artifactIds and directories deterministic.
DEFAULT_SLUGS = {
    "Core Features": "core-features",
    "Advisors": "advisors",
    "Agents": "agents",
    "ChatClient": "chat-client",
    "Evaluation and Testing": "evaluation-and-testing",
    "Memory": "memory",
    "Session API": "session-api",
    "Model Context Protocol": "model-context-protocol",
    "MCP Annotations": "mcp-annotations",
    "MCP Client": "mcp-client",
    "MCP Server": "mcp-server",
    "Observability": "observability",
    "Prompts and Templates": "prompts-and-templates",
    "Resilience and Safety": "resilience-and-safety",
    "Retrieval Augmented Generation": "retrieval-augmented-generation",
    "ETL Pipeline": "etl-pipeline",
    "Vector Store API": "vector-store-api",
    "Structured Output": "structured-output",
    "Tool Calling": "tool-calling",
    "Tool Search": "tool-search",
    "Get Started": "get-started",
    "Integrations": "integrations",
    "Document Readers": "document-readers",
    "Model Providers": "model-providers",
    "Amazon Bedrock": "amazon-bedrock",
    "Anthropic": "anthropic",
    "Google GenAI": "google-genai",
    "Google Vertex AI": "google-vertex-ai",
    "Mistral AI": "mistral-ai",
    "Ollama": "ollama",
    "OpenAI": "openai",
    "OpenAI-Compatible Endpoints": "openai-compatible-endpoints",
    "Quixotic AI Jinfer (Community)": "quixotic-ai-jinfer-community",
    "jitLLM (Community)": "jitllm-community",
    "Session and Memory Stores": "session-and-memory-stores",
    "Vector Stores": "vector-stores",
    "Model APIs": "model-apis",
    "Audio Models": "audio-models",
    "Overview": "overview",
    "Reference": "reference",
    "Resources": "resources",
    "Tutorials": "tutorials",
    "Upgrading": "upgrading",
    "Upgrade Notes": "upgrade-notes",
}


def pascal_from_title(title: str) -> str:
    """Keep internal acronym capitals (MCP, OpenAI), capitalise word starts."""
    words = re.findall(r"[A-Za-z0-9]+", title)
    return "".join(word[0].upper() + word[1:] for word in words)


def fallback_kebab(name: str) -> str:
    """Deterministic fallback for a new directory name; review brand names."""
    words = re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+", name)
    slug = "-".join(word.lower() for word in words)
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
        raise ValueError(
            f"Cannot derive a kebab-case artifactId from directory {name!r}; "
            "add an explicit mapping with --slug-map."
        )
    return slug


def sorted_spec_entries(directory: Path) -> list[str]:
    """Read the flat list under Obsidian custom-sort's sorting-spec."""
    path = directory / "sortspec.md"
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    start = next((i for i, line in enumerate(lines) if "sorting-spec:" in line), None)
    if start is None:
        return []
    entries: list[str] = []
    for line in lines[start + 1 :]:
        stripped = line.strip()
        if stripped == "---":
            break
        if not stripped:
            continue
        entries.append(stripped[2:].strip() if stripped.startswith("- ") else stripped)
    return entries


@dataclass
class Module:
    rel: str
    parent_rel: str
    artifact_id: str
    package: str
    kind: str  # aggregator | app | tests-container
    source_name: str
    app_class: str | None = None
    server_port: int | None = None
    modules: list[str] = field(default_factory=list)
    docs: list["DocTest"] = field(default_factory=list)

    @property
    def packaging(self) -> str:
        return "pom" if self.kind == "aggregator" else "jar"


@dataclass
class DocTest:
    source_note: str
    title: str
    module_rel: str
    package: str
    class_name: str
    uri: str


@dataclass
class Plan:
    vault: Path
    output: Path
    vault_name: str
    base_package: str
    group_id: str
    project_version: str
    boot_version: str
    spring_ai_version: str
    java_version: str
    lombok_version: str
    fastjson_version: str
    modules: dict[str, Module]
    root_modules: list[str]
    tests: list[DocTest]
    source_dir_count: int
    inherited_docs_count: int

    @property
    def counts(self) -> dict[str, int]:
        modules = list(self.modules.values())
        return {
            "source_directories": self.source_dir_count,
            "documents": len(self.tests),
            "poms": len(modules) + 1,
            "aggregator_poms": sum(m.kind == "aggregator" for m in modules),
            "jar_projects": sum(m.packaging == "jar" for m in modules),
            "tests_containers": sum(m.kind == "tests-container" for m in modules),
            "applications": sum(m.app_class is not None for m in modules),
            "tests": len(self.tests),
        }


def validate_base_package(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*", value):
        raise ValueError(f"Invalid Java base package: {value!r}")
    return value


def build_plan(args: argparse.Namespace) -> Plan:
    vault = Path(args.vault).resolve()
    if not vault.is_dir():
        raise ValueError(f"Vault is not a directory: {vault}")
    if not (vault / ".obsidian").is_dir():
        raise ValueError(f"{vault} does not look like an Obsidian vault (missing .obsidian/)")

    base_package = validate_base_package(args.base_package)
    group_id = validate_base_package(args.group_id or base_package)
    output = Path(args.output)
    if not output.is_absolute():
        output = vault / output
    output = output.resolve()
    if output == vault or vault not in output.parents:
        raise ValueError("The output repository must be a new subdirectory of the vault (default: labs).")
    if output.exists() and not args.dry_run:
        raise ValueError(f"Refusing to overwrite existing path: {output}")

    vault_name = args.vault_name or vault.name

    overrides = dict(DEFAULT_SLUGS)
    if args.slug_map:
        custom = json.loads(Path(args.slug_map).read_text(encoding="utf-8"))
        if not isinstance(custom, dict):
            raise ValueError("--slug-map must contain a JSON object of directory name -> kebab slug")
        overrides.update(custom)

    root_notes = [
        f for f in sorted(os.listdir(vault))
        if f.endswith(".md") and f != "sortspec.md" and (vault / f).is_file()
    ]
    if root_notes:
        raise ValueError(
            "Direct markdown notes at the vault root are not supported because labs/ has no test "
            f"container: {', '.join(root_notes)}"
        )

    # Discover original content directories, never assets/ or hidden directories.
    original: dict[str, dict] = {}
    for dirpath, dirnames, filenames in os.walk(vault):
        path = Path(dirpath)
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in EXCLUDED_DIRS and not d.startswith(".") and (path / d).resolve() != output
        )
        if path == vault:
            continue
        rel = path.relative_to(vault).as_posix()
        notes = sorted(
            (f[:-3] for f in filenames if f.endswith(".md") and f != "sortspec.md"),
            key=str.casefold,
        )
        original[rel] = {"name": path.name, "notes": notes}
    if not original:
        raise ValueError("No content directories found in vault.")

    children: dict[str, list[str]] = defaultdict(list)
    for rel in original:
        children[rel.rpartition("/")[0]].append(rel)
    for values in children.values():
        values.sort(key=lambda r: PurePosixPath(r).name.casefold())

    slug_by_rel: dict[str, str] = {}
    slug_parts_by_rel: dict[str, tuple[str, ...]] = {}
    for rel in sorted(original, key=lambda r: (r.count("/"), r)):
        name = original[rel]["name"]
        parent = rel.rpartition("/")[0]
        own_slug = overrides.get(name, fallback_kebab(name))
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", own_slug):
            raise ValueError(f"Not kebab-case: {name!r} -> {own_slug!r}")
        parent_parts = slug_parts_by_rel[parent] if parent else ()
        slug_parts_by_rel[rel] = parent_parts + (own_slug,)
        slug_by_rel[rel] = "/".join(slug_parts_by_rel[rel])

    modules: dict[str, Module] = {}
    artifact_ids: dict[str, str] = {"labs": "root"}
    for rel in sorted(original, key=lambda r: r):
        info = original[rel]
        parent = rel.rpartition("/")[0]
        out_rel = slug_by_rel[rel]
        artifact = PurePosixPath(out_rel).name
        if artifact in artifact_ids:
            raise ValueError(
                f"Duplicate artifactId/directory {artifact!r}: {artifact_ids[artifact]} and {rel}. "
                "Use --slug-map to disambiguate."
            )
        artifact_ids[artifact] = rel
        parts = slug_parts_by_rel[rel]
        package = ".".join([base_package] + [p.replace("-", "") for p in parts])
        kind = "aggregator" if children[rel] else "app"
        out_parent = PurePosixPath(out_rel).parent.as_posix()
        if out_parent == ".":
            out_parent = ""
        modules[out_rel] = Module(
            rel=out_rel, parent_rel=out_parent, artifact_id=artifact, package=package,
            kind=kind, source_name=info["name"],
        )

    # A mixed directory is a pom aggregator and cannot host IDE-run tests.
    # Move its direct notes into one dedicated jar child named <artifactId>-tests.
    synthetic: list[Module] = []
    for rel in sorted(original):
        orig_children = children[rel]
        notes = original[rel]["notes"]
        if not (orig_children and notes):
            continue
        parent_out = slug_by_rel[rel]
        parent_module = modules[parent_out]
        test_artifact = f"{parent_module.artifact_id}-tests"
        test_rel = f"{parent_out}/{test_artifact}"
        if test_artifact in artifact_ids or test_rel in modules:
            raise ValueError(f"Generated tests container collides: {test_rel}")
        artifact_ids[test_artifact] = rel
        candidate = pascal_from_title(parent_module.source_name + " Tests") + "Application"
        if len(candidate) > 40:
            acronym = "".join(
                word[0].upper()
                for word in re.findall(r"[A-Za-z0-9]+", parent_module.source_name)
                if word.lower() not in {"and", "or", "of", "the", "to", "a", "an"}
            )
            candidate = acronym + "TestsApplication"
        synthetic.append(Module(
            rel=test_rel, parent_rel=parent_out, artifact_id=test_artifact,
            package=parent_module.package, kind="tests-container",
            source_name=parent_module.source_name + " Tests", app_class=candidate,
        ))
    for module in synthetic:
        modules[module.rel] = module

    # A single naming algorithm for test classes, preserving internal acronyms.
    tests: list[DocTest] = []
    per_package: dict[tuple[str, str], list[str]] = defaultdict(list)
    inherited_docs = 0
    synthetic_by_parent = {m.parent_rel: m for m in synthetic}
    for rel in sorted(original, key=lambda r: r.casefold()):
        orig_children = children[rel]
        notes = original[rel]["notes"]
        orig_out = slug_by_rel[rel]
        orig_module = modules[orig_out]
        if orig_children:
            orig_module.modules = [PurePosixPath(slug_by_rel[c]).name for c in ordered_children(rel, children, vault)]
            if notes:
                host = synthetic_by_parent[orig_out]
                orig_module.modules.append(host.artifact_id)
                target = host
                inherited_docs += len(notes)
            else:
                target = None
        else:
            target = orig_module
        if notes:
            assert target is not None
            for title in notes:
                cls = pascal_from_title(title) + "Test"
                if not cls.isidentifier() or not cls[0].isupper():
                    raise ValueError(f"Cannot make a Java class name from document {title!r}")
                key = (target.rel, cls)
                if key in per_package:
                    raise ValueError(f"Duplicate test class {target.package}.{cls} from {title!r}")
                per_package[key].append(title)
                source_note = f"{rel}/{title}.md"
                uri = (
                    f"obsidian://adv-uri?vault={quote(vault_name, safe='')}"
                    f"&filepath={quote(source_note, safe='')}"
                )
                tests.append(DocTest(source_note, title, target.rel, target.package, cls, uri))
                target.docs.append(tests[-1])

    # Application classes for original leaf jar modules.
    for module in modules.values():
        if module.kind == "app":
            candidate = pascal_from_title(module.source_name) + "Application"
            module.app_class = candidate
    for module in modules.values():
        if module.app_class is not None:
            assert module.app_class.isidentifier() and module.app_class[0].isupper(), module

    # Order root modules by root sortspec, then any remaining children by name.
    root_order_names = sorted_spec_entries(vault)
    by_name = {PurePosixPath(c).name: c for c in children[""]}
    root_children: list[str] = []
    for entry in root_order_names:
        if entry in by_name and by_name[entry] not in root_children:
            root_children.append(by_name[entry])
    root_children += sorted((c for c in children[""] if c not in root_children), key=str.casefold)
    root_modules = [PurePosixPath(slug_by_rel[c]).name for c in root_children]

    # Allocate HTTP ports to the jar applications in Maven reactor pre-order
    # (root modules in navigation order, then each aggregator's modules in
    # document order). This is also the order in which Maven lists 'Building'.
    by_artifact = {module.artifact_id: module for module in modules.values()}

    def reactor_preorder(artifact_id: str):
        module = by_artifact[artifact_id]
        yield module
        for child_artifact in module.modules:
            yield from reactor_preorder(child_artifact)

    reactor_modules: list[Module] = []
    for artifact in root_modules:
        reactor_modules.extend(reactor_preorder(artifact))
    app_modules = [module for module in reactor_modules if module.packaging == "jar"]
    assert len(app_modules) == sum(module.app_class is not None for module in modules.values())
    for offset, module in enumerate(app_modules):
        module.server_port = 8080 + offset

    # Make sure no generated source path crosses the Windows legacy limit.
    max_len = 0
    for module in modules.values():
        if module.app_class is not None:
            p = output / module.rel / "src/main/java" / Path(*module.package.split(".")) / f"{module.app_class}.java"
            max_len = max(max_len, len(str(p)))
    for test in tests:
        p = output / test.module_rel / "src/test/java" / Path(*test.package.split(".")) / f"{test.class_name}.java"
        max_len = max(max_len, len(str(p)))
    if os.name == "nt" and max_len > 259:
        raise ValueError(f"Generated source path is {max_len} characters and exceeds Windows MAX_PATH; shorten output path or use --slug-map.")

    return Plan(
        vault=vault, output=output, vault_name=vault_name, base_package=base_package,
        group_id=group_id, project_version=args.project_version,
        boot_version=args.boot_version, spring_ai_version=args.spring_ai_version,
        java_version=args.java_version, lombok_version=args.lombok_version,
        fastjson_version=args.fastjson_version, modules=modules,
        root_modules=root_modules, tests=tests, source_dir_count=len(original),
        inherited_docs_count=inherited_docs,
    )


def ordered_children(original_rel: str, children: dict[str, list[str]], vault: Path) -> list[str]:
    candidates = children[original_rel]
    by_name = {PurePosixPath(child).name: child for child in candidates}
    ordered: list[str] = []
    for entry in sorted_spec_entries(vault / original_rel):
        if entry in by_name and by_name[entry] not in ordered:
            ordered.append(by_name[entry])
    ordered += sorted((c for c in candidates if c not in ordered), key=str.casefold)
    return ordered


def root_pom(plan: Plan) -> str:
    module_lines = "\n".join(f"        <module>{name}</module>" for name in plan.root_modules)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0"
         xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
         xsi:schemaLocation="http://maven.apache.org/POM/4.0.0 https://maven.apache.org/xsd/maven-4.0.0.xsd">
    <modelVersion>4.0.0</modelVersion>

    <parent>
        <groupId>org.springframework.boot</groupId>
        <artifactId>spring-boot-starter-parent</artifactId>
        <version>{plan.boot_version}</version>
        <relativePath/>
    </parent>

    <groupId>{plan.group_id}</groupId>
    <artifactId>labs</artifactId>
    <version>{plan.project_version}</version>
    <packaging>pom</packaging>
    <name>labs</name>
    <description>Spring AI {plan.spring_ai_version} documentation learning labs</description>

    <properties>
        <java.version>{plan.java_version}</java.version>
        <maven.compiler.source>{plan.java_version}</maven.compiler.source>
        <maven.compiler.target>{plan.java_version}</maven.compiler.target>
        <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
        <spring-ai.version>{plan.spring_ai_version}</spring-ai.version>
        <lombok.version>{plan.lombok_version}</lombok.version>
        <fastjson.version>{plan.fastjson_version}</fastjson.version>
    </properties>

    <modules>
{module_lines}
    </modules>

    <dependencyManagement>
        <dependencies>
            <dependency>
                <groupId>org.springframework.ai</groupId>
                <artifactId>spring-ai-bom</artifactId>
                <version>${{spring-ai.version}}</version>
                <type>pom</type>
                <scope>import</scope>
            </dependency>

            <dependency>
                <groupId>org.projectlombok</groupId>
                <artifactId>lombok</artifactId>
                <version>${{lombok.version}}</version>
            </dependency>

            <dependency>
                <groupId>com.alibaba</groupId>
                <artifactId>fastjson</artifactId>
                <version>${{fastjson.version}}</version>
            </dependency>
        </dependencies>
    </dependencyManagement>

    <dependencies>
        <dependency>
            <groupId>org.springframework.boot</groupId>
            <artifactId>spring-boot-starter-webmvc</artifactId>
        </dependency>

        <dependency>
            <groupId>org.projectlombok</groupId>
            <artifactId>lombok</artifactId>
            <scope>provided</scope>
        </dependency>

        <dependency>
            <groupId>com.alibaba</groupId>
            <artifactId>fastjson</artifactId>
        </dependency>
        <dependency>
            <groupId>org.springframework.boot</groupId>
            <artifactId>spring-boot-starter-test</artifactId>
            <scope>test</scope>
        </dependency>
    </dependencies>
</project>
"""


def module_pom(plan: Plan, module: Module) -> str:
    parent_artifact = PurePosixPath(module.parent_rel).name if module.parent_rel else "labs"
    modules_block = ""
    if module.kind == "aggregator":
        lines = "\n".join(f"        <module>{name}</module>" for name in module.modules)
        modules_block = f"\n    <modules>\n{lines}\n    </modules>\n"
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0"
         xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
         xsi:schemaLocation="http://maven.apache.org/POM/4.0.0 https://maven.apache.org/xsd/maven-4.0.0.xsd">
    <modelVersion>4.0.0</modelVersion>

    <parent>
        <groupId>{plan.group_id}</groupId>
        <artifactId>{parent_artifact}</artifactId>
        <version>{plan.project_version}</version>
        <relativePath>../pom.xml</relativePath>
    </parent>

    <artifactId>{module.artifact_id}</artifactId>
    <packaging>{module.packaging}</packaging>
{modules_block}</project>
"""


def application_java(module: Module) -> str:
    app = module.app_class
    return f"""package {module.package};

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

@SpringBootApplication
public class {app} {{

    public static void main(String[] args) {{
        SpringApplication.run({app}.class, args);
    }}
}}
"""


def test_java(test: DocTest) -> str:
    return f"""package {test.package};

import lombok.extern.slf4j.Slf4j;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;

/**
 * 对应文档：[{test.title}]({test.uri})
 */
@Slf4j
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
class {test.class_name} {{

    @LocalServerPort
    private int port;

    @Test
    void contextLoads() {{
        // TODO: 根据对应文档补充测试实现。
    }}
}}
"""


def application_yml(module: Module) -> str:
    return (
        "server:\n"
        f"  port: {module.server_port}\n"
        "spring:\n"
        "  application:\n"
        f"    name: {module.artifact_id}\n"
    )


GITIGNORE = """target/
.idea/
*.iml
.vscode/
.classpath
.project
.settings/
"""


def write_plan(plan: Plan) -> None:
    files: list[tuple[Path, str]] = []
    try:
        plan.output.mkdir(parents=True, exist_ok=False)
        files.append((plan.output / "pom.xml", root_pom(plan)))
        files.append((plan.output / ".gitignore", GITIGNORE))
        for module in plan.modules.values():
            base = plan.output / module.rel
            files.append((base / "pom.xml", module_pom(plan, module)))
            if module.app_class is not None:
                pkg = Path(*module.package.split("."))
                files.append((base / "src/main/java" / pkg / f"{module.app_class}.java", application_java(module)))
                files.append((base / "src/main/resources/application.yml", application_yml(module)))
            for test in module.docs:
                pkg = Path(*test.package.split("."))
                files.append((base / "src/test/java" / pkg / f"{test.class_name}.java", test_java(test)))
        for path, content in files:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="\n")
        verify_written(plan, files)
    except BaseException:
        if plan.output.exists():
            shutil.rmtree(plan.output)
        raise


def verify_written(plan: Plan, files: list[tuple[Path, str]]) -> None:
    for path, expected in files:
        if path.read_text(encoding="utf-8") != expected:
            raise RuntimeError(f"Written file differs from generated content: {path}")
    for pom_path in plan.output.rglob("pom.xml"):
        ET.parse(pom_path)
    actual = {p.relative_to(plan.output).as_posix() for p in plan.output.rglob("*") if p.is_file()}
    expected_files = {p.relative_to(plan.output).as_posix() for p, _ in files}
    if actual != expected_files:
        raise RuntimeError("Generated file set does not match the plan.")
    tests = [p for p in actual if "/src/test/java/" in p]
    apps = [p for p in actual if "/src/main/java/" in p and p.endswith("Application.java")]
    assert len(tests) == len(plan.tests)
    assert len(apps) == plan.counts["applications"]


def summary(plan: Plan) -> dict:
    return {
        "vault": str(plan.vault),
        "output": str(plan.output),
        "vault_name": plan.vault_name,
        "base_package": plan.base_package,
        "counts": plan.counts,
        "documents_hosted_by_tests_container": plan.inherited_docs_count,
        "root_modules": plan.root_modules,
        "modules": [
            {
                "dir": m.rel, "artifactId": m.artifact_id, "packaging": m.packaging,
                "kind": m.kind, "package": m.package, "appClass": m.app_class,
                "serverPort": m.server_port,
                "modules": m.modules, "tests": [t.class_name for t in m.docs],
            }
            for m in plan.modules.values()
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", default=".", help="Obsidian vault root (default: current directory)")
    parser.add_argument("--output", default="labs", help="New repository directory relative to vault, or an absolute path (default: labs)")
    parser.add_argument("--base-package", required=True, help="Java base package, also default groupId, e.g. com.example.labs")
    parser.add_argument("--group-id", help="Maven groupId if different from --base-package")
    parser.add_argument("--vault-name", help="Obsidian vault name in advanced-URI (default: vault directory name)")
    parser.add_argument("--project-version", default="0.0.1-SNAPSHOT")
    parser.add_argument("--boot-version", default="4.2.0")
    parser.add_argument("--spring-ai-version", default="2.1.1")
    parser.add_argument("--java-version", default="21")
    parser.add_argument("--lombok-version", default="1.18.36")
    parser.add_argument("--fastjson-version", default="1.2.83")
    parser.add_argument("--slug-map", help="Optional JSON file overriding directory display name -> kebab-case artifactId")
    parser.add_argument("--dry-run", action="store_true", help="Print the plan without writing")
    parser.add_argument("--json", action="store_true", help="Print machine-readable summary")
    args = parser.parse_args(argv)
    try:
        plan = build_plan(args)
        if not args.dry_run:
            write_plan(plan)
        result = summary(plan)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            c = plan.counts
            action = "Planned" if args.dry_run else "Created"
            print(f"{action} {plan.output}")
            print(f"  source directories: {c['source_directories']}; documents: {c['documents']}")
            print(f"  POMs: {c['poms']} (aggregators: {c['aggregator_poms']}); jar projects: {c['jar_projects']}")
            print(f"  application classes: {c['applications']}; test containers: {c['tests_containers']}; tests: {c['tests']}")
        return 0
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
