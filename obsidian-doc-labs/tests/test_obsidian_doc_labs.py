from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "obsidian_doc_labs.py"
SPEC = importlib.util.spec_from_file_location("obsidian_doc_labs", SCRIPT)
assert SPEC and SPEC.loader
LABS = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = LABS
SPEC.loader.exec_module(LABS)


def write(path: Path, text: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


class ObsidianDocLabsTests(unittest.TestCase):
    def make_vault(self, root: Path) -> Path:
        vault = root / "vault"
        (vault / ".obsidian").mkdir(parents=True)
        write(vault / "sortspec.md", "---\nsorting-spec: |-\n  Overview\n  Core Features\n---\n")
        write(vault / "Overview/Overview.md")
        write(vault / "Overview/AI Concepts.md")
        write(vault / "Core Features/Core Features.md")
        write(vault / "Core Features/Multimodality.md")
        write(vault / "Core Features/sortspec.md", "---\nsorting-spec: |-\n  Memory\n  Agents\n---\n")
        write(vault / "Core Features/Memory/Memory.md")
        write(vault / "Core Features/Memory/Chat Memory (Legacy).md")
        write(vault / "Core Features/Memory/sortspec.md", "---\nsorting-spec: |-\n  Session API\n---\n")
        write(vault / "Core Features/Memory/Session API/Session API.md")
        write(vault / "Core Features/Agents/Agents.md")
        write(vault / "Core Features/Agents/Agent＜I, O＞ (Incubating).md")
        write(vault / ".obsidian/workspace.json", "{}")
        write(vault / "Overview/assets/ignored.md", "ignored")
        return vault

    def make_args(self, vault: Path, **overrides):
        args = {
            "vault": str(vault), "output": "labs", "base_package": "com.example.labs",
            "group_id": None, "vault_name": "test-vault", "project_version": "0.0.1-SNAPSHOT",
            "boot_version": "4.2.0", "spring_ai_version": "2.1.1", "java_version": "21",
            "lombok_version": "1.18.36", "fastjson_version": "1.2.83",
            "slug_map": None, "dry_run": False,
        }
        args.update(overrides)
        return LABS.argparse.Namespace(**args)

    def test_recreates_expected_layout_without_overwriting(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault = self.make_vault(Path(tmp))
            args = self.make_args(vault)
            plan = LABS.build_plan(args)
            self.assertEqual(plan.counts, {
                "source_directories": 5, "documents": 9, "poms": 8,
                "aggregator_poms": 2, "jar_projects": 5, "tests_containers": 2,
                "applications": 5, "tests": 9,
            })
            self.assertEqual(plan.inherited_docs_count, 4)
            self.assertEqual(plan.root_modules, ["overview", "core-features"])
            LABS.write_plan(plan)
            out = vault / "labs"
            self.assertTrue((out / "pom.xml").exists())
            self.assertFalse((out / "Overview/assets").exists())

            # Aggregators only aggregate; direct-doc tests live in jar children.
            self.assertIn("<packaging>pom</packaging>", (out / "core-features/pom.xml").read_text(encoding="utf-8"))
            self.assertIn("<module>core-features-tests</module>", (out / "core-features/pom.xml").read_text(encoding="utf-8"))
            self.assertIn("<module>memory-tests</module>", (out / "core-features/memory/pom.xml").read_text(encoding="utf-8"))
            self.assertFalse((out / "core-features/src").exists())
            self.assertFalse((out / "core-features/target").exists())
            self.assertTrue((out / "core-features/core-features-tests/pom.xml").exists())
            self.assertTrue((out / "core-features/memory/memory-tests/pom.xml").exists())

            test = out / "core-features/core-features-tests/src/test/java/com/example/labs/corefeatures/MultimodalityTest.java"
            text = test.read_text(encoding="utf-8")
            for token in [
                "@Slf4j", "import lombok.extern.slf4j.Slf4j;",
                "@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)",
                "import org.springframework.boot.test.web.server.LocalServerPort;",
                "@LocalServerPort", "private int port;", "void contextLoads()",
            ]:
                self.assertEqual(text.count(token), 1, token)
            self.assertNotIn("@Disabled", text)

            app = out / "core-features/core-features-tests/src/main/java/com/example/labs/corefeatures/CoreFeaturesTestsApplication.java"
            self.assertTrue(app.exists())
            self.assertIn("package com.example.labs.corefeatures;", app.read_text(encoding="utf-8"))
            self.assertTrue((out / "core-features/agents/src/main/java/com/example/labs/corefeatures/agents/AgentsApplication.java").exists())
            self.assertTrue((out / "core-features/memory/session-api/src/main/java/com/example/labs/corefeatures/memory/sessionapi/SessionAPIApplication.java").exists())
            # YAML configuration and deterministic sequential ports in Maven
            # reactor pre-order: overview first, then Core Features' jar apps.
            self.assertEqual(
                (out / "overview/src/main/resources/application.yml").read_text(encoding="utf-8"),
                "server:\n  port: 8080\nspring:\n  application:\n    name: overview\n",
            )
            self.assertEqual(
                (out / "core-features/memory/session-api/src/main/resources/application.yml").read_text(encoding="utf-8"),
                "server:\n  port: 8081\nspring:\n  application:\n    name: session-api\n",
            )
            self.assertEqual(
                (out / "core-features/memory/memory-tests/src/main/resources/application.yml").read_text(encoding="utf-8"),
                "server:\n  port: 8082\nspring:\n  application:\n    name: memory-tests\n",
            )
            self.assertEqual(
                (out / "core-features/agents/src/main/resources/application.yml").read_text(encoding="utf-8"),
                "server:\n  port: 8083\nspring:\n  application:\n    name: agents\n",
            )
            self.assertEqual(
                (out / "core-features/core-features-tests/src/main/resources/application.yml").read_text(encoding="utf-8"),
                "server:\n  port: 8084\nspring:\n  application:\n    name: core-features-tests\n",
            )
            self.assertEqual(list(out.rglob("application.properties")), [])
            ports = sorted(m.server_port for m in plan.modules.values() if m.server_port is not None)
            self.assertEqual(ports, [8080, 8081, 8082, 8083, 8084])
            self.assertFalse((out / "core-features/src/main").exists())

            # Advanced-URI spelling, including the fullwidth punctuation note.
            weird = out / "core-features/agents/src/test/java/com/example/labs/corefeatures/agents/AgentIOIncubatingTest.java"
            comment = next(line for line in weird.read_text(encoding="utf-8").splitlines() if line.startswith(" * 对应文档"))
            self.assertEqual(comment, " * 对应文档：[Agent＜I, O＞ (Incubating)](obsidian://adv-uri?vault=test-vault&filepath=Core%20Features%2FAgents%2FAgent%EF%BC%9CI%2C%20O%EF%BC%9E%20%28Incubating%29.md)")
            uri = comment[comment.index("(") + 1 : -1]
            filepath = parse_qs(urlsplit(uri).query)["filepath"][0]
            self.assertEqual(filepath, "Core Features/Agents/Agent＜I, O＞ (Incubating).md")

            root_pom = (out / "pom.xml").read_text(encoding="utf-8")
            self.assertIn("<name>labs</name>", root_pom)
            self.assertIn("<groupId>com.example.labs</groupId>", root_pom)
            self.assertIn("<artifactId>spring-boot-starter-webmvc</artifactId>", root_pom)
            self.assertIn("<artifactId>lombok</artifactId>\n            <scope>provided</scope>", root_pom)
            self.assertIn("<artifactId>fastjson</artifactId>\n        </dependency>", root_pom)
            self.assertEqual(list(out.rglob("*.iml")), [])
            self.assertEqual(len([p for p in out.rglob("*.java") if "/src/test/java/" in p.as_posix()]), 9)
            self.assertEqual(len([p for p in out.rglob("*.java") if "/src/main/java/" in p.as_posix()]), 5)

            # A second run must refuse to overwrite a user's working labs.
            args.dry_run = False
            with self.assertRaises(ValueError):
                LABS.build_plan(args)

    def test_dry_run_does_not_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault = self.make_vault(Path(tmp))
            plan = LABS.build_plan(self.make_args(vault, dry_run=True, base_package="org.acme.ai"))
            self.assertEqual(plan.counts["applications"], 5)
            self.assertEqual(plan.base_package, "org.acme.ai")
            self.assertFalse((vault / "labs").exists())

    def test_naming_rules(self):
        self.assertEqual(LABS.pascal_from_title("What is Spring AI") + "Test", "WhatIsSpringAITest")
        self.assertEqual(LABS.pascal_from_title("MCP 2026-07-28 Connections") + "Test", "MCP20260728ConnectionsTest")
        self.assertEqual(LABS.pascal_from_title("Agent＜I, O＞ (Incubating)") + "Test", "AgentIOIncubatingTest")
        self.assertEqual(LABS.pascal_from_title("Guide： Dynamic Tool Discovery") + "Test", "GuideDynamicToolDiscoveryTest")
        self.assertEqual(LABS.DEFAULT_SLUGS["ChatClient"], "chat-client")
        self.assertEqual(LABS.DEFAULT_SLUGS["Google GenAI"], "google-genai")
        self.assertEqual(LABS.DEFAULT_SLUGS["OpenAI-Compatible Endpoints"], "openai-compatible-endpoints")
        self.assertEqual(LABS.fallback_kebab("Data Stores"), "data-stores")

    def test_spring_ai_baseline_mapping_covers_all_known_directories(self):
        self.assertEqual(len(LABS.DEFAULT_SLUGS), 44)
        self.assertEqual(len(set(LABS.DEFAULT_SLUGS.values())), 44)


if __name__ == "__main__":
    unittest.main()
