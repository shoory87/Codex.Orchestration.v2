from __future__ import annotations

import tempfile
import subprocess
import unittest
from pathlib import Path

from scripts.validate_orchestration import validate_agents, validate_skill


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class OrchestrationValidatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        (self.root / ".codex" / "agents").mkdir(parents=True)
        (self.root / ".agents" / "skills" / "codex-orchestrator").mkdir(parents=True)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def write_valid_agents(self) -> None:
        (self.root / ".codex" / "config.toml").write_text(
            'model = "gpt-5.6-sol"\n'
            'model_reasoning_effort = "high"\n'
            'sandbox_mode = "read-only"\n\n'
            '[agents]\nmax_threads = 4\nmax_depth = 1\n',
            encoding="utf-8",
        )
        agents = {
            "deep-reasoner": ("gpt-5.6-sol", "xhigh", "read-only"),
            "worker": ("gpt-5.6-terra", "medium", "workspace-write"),
            "runner": ("gpt-5.6-luna", "low", "read-only"),
            "reviewer": ("gpt-5.6-terra", "high", "read-only"),
        }
        for name, (model, effort, sandbox) in agents.items():
            (self.root / ".codex" / "agents" / f"{name}.toml").write_text(
                f'name = "{name}"\n'
                f'description = "{name} role"\n'
                f'model = "{model}"\n'
                f'model_reasoning_effort = "{effort}"\n'
                f'sandbox_mode = "{sandbox}"\n'
                'developer_instructions = "Return structured evidence."\n',
                encoding="utf-8",
            )

    def write_valid_skill(self) -> None:
        (self.root / ".agents" / "skills" / "codex-orchestrator" / "SKILL.md").write_text(
            "---\n"
            "name: codex-orchestrator\n"
            "description: Route implementation and review through custom agents.\n"
            "---\n\n"
            "Use deep-reasoner, worker, runner, and reviewer.\n"
            "Do not let overlapping workers edit the same path.\n"
            "The hosted v2 schema uses Invoke-CodexOrchestration.ps1.\n"
            "Preserve the read-only policy and never modify global config.\n"
            "Return status, files, validation, risks, and next action.\n",
            encoding="utf-8",
        )

    def test_valid_contract_has_no_errors(self) -> None:
        self.write_valid_agents()
        self.write_valid_skill()
        self.assertEqual(validate_agents(self.root), [])
        self.assertEqual(validate_skill(self.root), [])

    def test_worker_must_be_the_only_workspace_writer(self) -> None:
        self.write_valid_agents()
        worker = self.root / ".codex" / "agents" / "worker.toml"
        worker.write_text(worker.read_text(encoding="utf-8").replace("workspace-write", "read-only"), encoding="utf-8")
        errors = validate_agents(self.root)
        self.assertIn("worker sandbox_mode must be workspace-write", errors)

    def test_skill_requires_all_roles_and_overlap_rule(self) -> None:
        self.write_valid_skill()
        skill = self.root / ".agents" / "skills" / "codex-orchestrator" / "SKILL.md"
        skill.write_text(skill.read_text(encoding="utf-8").replace("reviewer", "auditor"), encoding="utf-8")
        errors = validate_skill(self.root)
        self.assertIn("skill must mention reviewer", errors)

    def test_cli_accepts_only_a_canonical_named_pilot_profile(self) -> None:
        passing = subprocess.run(
            (
                "python",
                "scripts/validate_orchestration.py",
                "--root",
                ".",
                "--scope",
                "all",
                "--role-profile",
                "p2-worker-luna-reviewer-medium",
            ),
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            cwd=PROJECT_ROOT,
        )
        rejected = subprocess.run(
            (
                "python",
                "scripts/validate_orchestration.py",
                "--root",
                ".",
                "--scope",
                "all",
                "--role-profile",
                "../injected-profile",
            ),
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            cwd=PROJECT_ROOT,
        )

        self.assertEqual(passing.returncode, 0, passing.stdout + passing.stderr)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("profile", rejected.stdout.lower())

if __name__ == "__main__":
    unittest.main()
