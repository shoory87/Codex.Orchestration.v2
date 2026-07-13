from __future__ import annotations

import importlib.util
import json
import shlex
import sys
import unittest
from pathlib import Path
from types import ModuleType


ROOT = Path(__file__).resolve().parents[1]
RUNTIME = (
    ROOT
    / "plugins"
    / "codex-orchestration-v2"
    / "skills"
    / "codex-orchestrator-v2"
    / "scripts"
    / "run_orchestration.py"
)
PUBLIC_DOCS = (
    ROOT / "README.md",
    ROOT / "docs" / "INSTALL.en.md",
    ROOT / "docs" / "INSTALL.ko.md",
    ROOT / "docs" / "design.md",
    ROOT / "docs" / "pilot-evaluation.md",
    ROOT / "docs" / "v0.2-design.md",
    ROOT / "docs" / "v0.2-handoff.ko.md",
    ROOT / ".agents" / "skills" / "codex-orchestrator-v2" / "SKILL.md",
    ROOT / "plugins" / "codex-orchestration-v2" / "skills" / "codex-orchestrator-v2" / "SKILL.md",
)


def load_runtime() -> ModuleType:
    spec = importlib.util.spec_from_file_location("v0_2_docs_runtime", RUNTIME)
    if spec is None or spec.loader is None:
        raise AssertionError("runtime entrypoint could not be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def contract_issues(corpus: str) -> list[str]:
    required = (
        "python-legacy",
        "powershell-legacy",
        "orchestrated-v1",
        "six-stage",
        "eight-stage",
        "one correction",
        "outside the target workspace",
        "not network isolation",
        "soft task scope",
        "no automatic redaction",
        "no retention management",
        "configured marketplace sources",
        "mutable beta reference",
        "Windows live",
        "macOS/Linux package",
        "feature-row success",
        "full acceptance gate",
        "public beta",
        "no release action",
        "evaluation mode",
        "public route",
    )
    prohibited = (
        "allowed files is enforced",
        "marketplace changes no settings",
        "macOS live passed",
        "network isolation is enforced",
        "automatic redaction is provided",
        "this is a stable release",
    )
    issues = [f"missing:{marker}" for marker in required if marker not in corpus]
    issues.extend(f"prohibited:{marker}" for marker in prohibited if marker in corpus)
    return issues


class V02DocumentationContractTests(unittest.TestCase):
    def test_public_docs_cover_beta_boundaries_and_delivery_status(self) -> None:
        # Given: every public v0.2 documentation surface.
        corpus = "\n".join(path.read_text(encoding="utf-8") for path in PUBLIC_DOCS)

        # When: the safety and delivery language is checked.
        issues = contract_issues(corpus)

        # Then: required limitations are present and unsafe claims are absent.
        self.assertEqual(issues, [])

    def test_negative_claim_mutations_are_rejected(self) -> None:
        # Given: a corpus containing every required marker.
        corpus = "\n".join(path.read_text(encoding="utf-8") for path in PUBLIC_DOCS)
        unsafe_claims = (
            "allowed files is enforced",
            "marketplace changes no settings",
            "macOS live passed",
        )

        # When/Then: each unsafe temporary mutation is classified as prohibited.
        for claim in unsafe_claims:
            with self.subTest(claim=claim):
                self.assertIn(f"prohibited:{claim}", contract_issues(corpus + "\n" + claim))

    def test_documented_python_commands_parse_with_the_runtime_parser(self) -> None:
        # Given: one-line examples explicitly tagged for parser verification.
        commands: list[str] = []
        for path in PUBLIC_DOCS:
            lines = path.read_text(encoding="utf-8").splitlines()
            commands.extend(line for line in lines if "run_orchestration.py --workspace" in line)
        self.assertGreaterEqual(len(commands), 4)
        parser = load_runtime()._parser()

        # When/Then: every example uses the public route, task file, external evidence, and policy flag.
        for command in commands:
            with self.subTest(command=command):
                arguments = shlex.split(command)[2:]
                parsed = parser.parse_args(arguments)
                self.assertEqual(parsed.route, "orchestrated")
                self.assertIsNotNone(parsed.task_file)
                self.assertIn("orchestration-evidence", str(parsed.output_directory))
                self.assertIn(parsed.research_scope, ("local", "web"))

    def test_manifest_and_skill_invocation_are_v0_2(self) -> None:
        # Given: installable metadata and the agent-facing prompt.
        manifest = json.loads(
            ROOT.joinpath("plugins", "codex-orchestration-v2", ".codex-plugin", "plugin.json").read_text(
                encoding="utf-8"
            )
        )
        prompt = ROOT.joinpath(
            "plugins", "codex-orchestration-v2", "skills", "codex-orchestrator-v2", "agents", "openai.yaml"
        ).read_text(encoding="utf-8")

        # When/Then: package identity and explicit skill invocation are current.
        self.assertEqual(manifest["version"], "0.2.0")
        self.assertEqual(manifest["name"], "codex-orchestration-v2")
        self.assertIn("$codex-orchestrator-v2", prompt)
        self.assertNotIn("Use -orchestrator", prompt)


if __name__ == "__main__":
    unittest.main()
