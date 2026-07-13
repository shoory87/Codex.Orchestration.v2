from __future__ import annotations

import json
from pathlib import Path
from typing import TypedDict

from tests.pilot_evaluation_test_support import AGENTS
from tests.wrapper_test_support import WrapperTestCase


class CapturedInvocation(TypedDict, total=False):
    model: str
    reasoning_effort: str
    sandbox: str
    role_session: bool
    effective_sandbox: str
    user_config_loaded: bool


class WrapperWindowsSandboxTests(WrapperTestCase):
    def _captured_invocation(self, output: Path) -> CapturedInvocation:
        return json.loads(
            output.joinpath("captured-invocation.json").read_text(encoding="utf-8")
        )

    def test_strict_config_requires_an_exact_role_tuple(self) -> None:
        contract = self.root / ".codex" / "agents" / "runner.toml"
        contract.write_text(
            contract.read_text(encoding="utf-8").replace(
                'model_reasoning_effort = "low"',
                'model_reasoning_effort = "medium"',
            ),
            encoding="utf-8",
        )
        output = self.root / "work" / "unrecognized-tuple"

        self.run_role_session(output_directory=output)

        captured = self._captured_invocation(output)
        self.assertFalse(captured["role_session"])

    def test_windows_user_config_allows_only_worker_to_write(self) -> None:
        self.codex_home.joinpath("config.toml").write_text(
            '[windows]\nsandbox = "elevated"\n',
            encoding="utf-8",
        )
        probe = self.root / "worker-write-probe.txt"

        for role, (_, _, sandbox) in AGENTS.items():
            with self.subTest(role=role):
                probe.unlink(missing_ok=True)
                output = self.root / "work" / f"windows-{role}"
                process = self.run_role_session(
                    role,
                    output_directory=output,
                    environment={"PILOT_STUB_SIMULATE_WINDOWS_SANDBOX": "1"},
                )
                self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
                payload = json.loads(process.stdout)

                captured = self._captured_invocation(output)
                self.assertIn("user_config_loaded", captured)
                self.assertTrue(captured["user_config_loaded"])
                self.assertEqual(payload["result"]["sandbox"], sandbox)
                self.assertEqual(probe.is_file(), role == "worker")
