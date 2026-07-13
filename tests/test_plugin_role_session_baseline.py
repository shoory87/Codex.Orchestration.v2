from __future__ import annotations

import json
from pathlib import Path

from tests.pilot_evaluation_test_support import DEVELOPER_INSTRUCTIONS
from tests.wrapper_test_support import WrapperTestCase


class PowerShellSessionCharacterizationTests(WrapperTestCase):
    def test_current_success_contract_is_pinned_before_python_port(self) -> None:
        output = self.root / "work" / "characterization-success"
        process = self.run_role_session(
            task_prompt="현재 작업\n$HOME; $(literal) & 끝",
            upstream_context="verified context",
            output_directory=output,
            environment={
                "CODEX_INTERNAL_ORIGINATOR_OVERRIDE": "parent-origin",
                "CODEX_THREAD_ID": "parent-thread",
                "CODEX_PERMISSION_PROFILE": "parent-profile",
            },
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)["result"]
        captured = self.read_role_capture(output)
        self.assertEqual(
            (
                captured["strict_config"], captured["color"], captured["model"],
                captured["sandbox"], captured["reasoning_effort"],
                captured["output_schema"], Path(captured["output_last_message"]).name,
            ),
            (True, "never", "gpt-5.6-luna", "read-only", "low", "", "final.txt"),
        )
        prompt = output.joinpath("captured-prompt.txt").read_text(encoding="utf-8-sig")
        self.assertEqual(
            prompt,
            "\n".join(
                (
                    "Do not spawn or use subagents. Act only as the requested role.",
                    DEVELOPER_INSTRUCTIONS["runner"], "", "Original task:", "현재 작업",
                    "$HOME; $(literal) & 끝", "", "Upstream context:", "verified context", "",
                )
            ),
        )
        self.assertEqual(set(captured["environment"].values()), {False})
        self.assertTrue(result["valid"])
        self.assertEqual(
            (
                result["thread_id"], result["model"], result["reasoning_effort"],
                result["sandbox"], result["completion"],
            ),
            (
                Path(result["source_rollout"]).stem.removeprefix("rollout-"),
                "gpt-5.6-luna", "low", "read-only", "task_complete",
            ),
        )

    def test_current_failure_contract_preserves_artifacts_and_exit_code(self) -> None:
        output = self.root / "work" / "characterization-failure"
        process = self.run_role_session(
            output_directory=output,
            environment={
                "PILOT_STUB_INVALID_JSON": "1",
                "PILOT_STUB_EMPTY_FINAL": "1",
                "PILOT_STUB_MISSING_ROLLOUT": "1",
                "PILOT_STUB_EXIT_CODE": "7",
            },
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)["result"]
        self.assertFalse(result["valid"])
        self.assertEqual(result["exit_code"], 7)
        self.assertEqual(Path(result["events"]).read_text(encoding="utf-8"), "not-json\n")
        self.assertEqual(result["source_rollout"], "")
        self.assertIn(
            "Invalid JSON stdout",
            Path(result["diagnostics"]).read_text(encoding="utf-8-sig"),
        )
