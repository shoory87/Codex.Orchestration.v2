from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import TypedDict

from tests.pilot_evaluation_test_support import (
    AGENTS,
    DEVELOPER_INSTRUCTIONS,
)
from tests.wrapper_test_support import WrapperTestCase


class RoleResult(TypedDict):
    role: str
    thread_id: str
    model: str
    reasoning_effort: str
    sandbox: str
    completion: str
    exit_code: int
    valid: bool
    events: str
    diagnostics: str
    final: str
    source_rollout: str
    started_at: str
    completed_at: str
    output_schema: str


class HarnessPayload(TypedDict):
    result: RoleResult
    environment_after: dict[str, str]


class WrapperRoleSessionTests(WrapperTestCase):
    def _role_result(self, process: subprocess.CompletedProcess[str]) -> HarnessPayload:
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        return json.loads(process.stdout)

    def _assert_invalid(self, environment: dict[str, str]) -> RoleResult:
        payload = self._role_result(self.run_role_session(environment=environment))
        self.assertFalse(payload["result"]["valid"])
        return payload["result"]

    def test_passes_exact_contract_and_isolates_environment_for_every_role(self) -> None:
        for role, (model, effort, sandbox) in AGENTS.items():
            with self.subTest(role=role):
                output = self.root / "work" / role
                payload = self._role_result(self.run_role_session(role, output_directory=output))
                captured = self.read_role_capture(output)

                self.assertTrue(payload["result"]["valid"])
                self.assertEqual(captured["model"], model)
                self.assertEqual(captured["reasoning_effort"], effort)
                self.assertEqual(captured["sandbox"], sandbox)
                self.assertTrue(captured["ignore_user_config"])
                self.assertTrue(captured["strict_config"])
                self.assertEqual(captured["color"], "never")
                self.assertFalse(captured["environment"]["CODEX_INTERNAL_ORIGINATOR_OVERRIDE_PRESENT"])
                self.assertFalse(captured["environment"]["CODEX_THREAD_ID_PRESENT"])
                self.assertFalse(captured["environment"]["CODEX_PERMISSION_PROFILE_PRESENT"])

    def test_prompt_preserves_utf8_instructions_and_bounded_context(self) -> None:
        output = self.root / "work" / "utf8"
        task = "원본 작업: README를 확인하세요."
        context = "검증된 상류 결과만 전달합니다."

        self._role_result(
            self.run_role_session(
                task_prompt=task,
                upstream_context=context,
                output_directory=output,
            )
        )

        prompt = output.joinpath("captured-prompt.txt").read_text(encoding="utf-8")
        self.assertIn("Do not spawn or use subagents. Act only as the requested role.", prompt)
        self.assertIn(DEVELOPER_INSTRUCTIONS["runner"], prompt)
        self.assertIn(f"Original task:\n{task}", prompt)
        self.assertIn(f"Upstream context:\n{context}", prompt)

    def test_empty_upstream_context_is_rendered_as_none(self) -> None:
        output = self.root / "work" / "no-context"

        self._role_result(self.run_role_session(output_directory=output))

        prompt = output.joinpath("captured-prompt.txt").read_text(encoding="utf-8")
        self.assertIn("Upstream context:\nNone.", prompt)

    def test_artifacts_are_confined_to_owned_output_directory(self) -> None:
        output = self.root / "work" / "owned"

        result = self._role_result(self.run_role_session(output_directory=output))["result"]

        owned = output.resolve()
        for field in ("events", "diagnostics", "final"):
            self.assertTrue(Path(result[field]).resolve().is_relative_to(owned), field)

    def test_restores_parent_environment_after_invocation(self) -> None:
        payload = self._role_result(self.run_role_session())

        for name, value in payload["environment_after"].items():
            self.assertEqual(value, f"parent-{name}")

    def test_passes_optional_output_schema(self) -> None:
        schema = self.root / "reviewer-output.schema.json"
        schema.write_text("{}\n", encoding="utf-8")
        output = self.root / "work" / "schema"

        payload = self._role_result(
            self.run_role_session(
                "reviewer",
                output_directory=output,
                output_schema=schema,
            )
        )

        captured = self.read_role_capture(output)
        final = json.loads(Path(payload["result"]["final"]).read_text(encoding="utf-8"))
        self.assertEqual(captured["output_schema"], str(schema))
        self.assertEqual(final["verdict"], "approved")

    def test_keeps_stderr_out_of_json_events(self) -> None:
        output = self.root / "work" / "diagnostic"

        result = self._role_result(
            self.run_role_session(
                output_directory=output,
                environment={"PILOT_STUB_DIAGNOSTIC": "1"},
            )
        )["result"]

        event_lines = Path(result["events"]).read_text(encoding="utf-8-sig").splitlines()
        self.assertTrue(all(json.loads(line) for line in event_lines if line.strip()))
        self.assertIn("stub diagnostic", Path(result["diagnostics"]).read_text(encoding="utf-8-sig"))

    def test_rejects_unknown_role(self) -> None:
        result = self.run_role_session("unknown")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unknown", result.stderr.lower())

    def test_rejects_missing_contract_file(self) -> None:
        self.root.joinpath(".codex", "agents", "runner.toml").unlink()

        result = self.run_role_session()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing", result.stderr.lower())

    def test_rejects_missing_contract_key(self) -> None:
        contract = self.root / ".codex" / "agents" / "runner.toml"
        contract.write_text(
            contract.read_text(encoding="utf-8").replace('model = "gpt-5.6-luna"\n', ""),
            encoding="utf-8",
        )

        result = self.run_role_session()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("model", result.stderr.lower())

    def test_rejects_empty_developer_instructions(self) -> None:
        contract = self.root / ".codex" / "agents" / "runner.toml"
        text = contract.read_text(encoding="utf-8")
        contract.write_text(
            text.replace(DEVELOPER_INSTRUCTIONS["runner"], "   "),
            encoding="utf-8",
        )

        result = self.run_role_session()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("developer_instructions", result.stderr.lower())

    def test_rejects_role_path_escape(self) -> None:
        result = self.run_role_session("..\\runner")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("role", result.stderr.lower())

    def test_rejects_wrong_persisted_tuple(self) -> None:
        for name in (
            "PILOT_STUB_MODEL_OVERRIDE",
            "PILOT_STUB_EFFORT_OVERRIDE",
            "PILOT_STUB_SANDBOX_OVERRIDE",
        ):
            with self.subTest(name=name):
                self._assert_invalid({name: "wrong-value"})

    def test_rejects_invalid_json_stdout(self) -> None:
        self._assert_invalid({"PILOT_STUB_INVALID_JSON": "1"})

    def test_rejects_blank_final_response(self) -> None:
        self._assert_invalid({"PILOT_STUB_EMPTY_FINAL": "1"})

    def test_preserves_nonzero_exit_code_and_rejects_result(self) -> None:
        result = self._assert_invalid({"PILOT_STUB_EXIT_CODE": "7"})

        self.assertEqual(result["exit_code"], 7)

    def test_rejects_absent_thread_id(self) -> None:
        self._assert_invalid({"PILOT_STUB_OMIT_THREAD_ID": "1"})

    def test_rejects_missing_rollout(self) -> None:
        self._assert_invalid({"PILOT_STUB_MISSING_ROLLOUT": "1"})

    def test_rejects_incomplete_completion(self) -> None:
        result = self._assert_invalid({"PILOT_STUB_INCOMPLETE_COMPLETION": "1"})

        self.assertNotEqual(result["completion"], "task_complete")

    def test_rejects_output_path_with_parent_traversal(self) -> None:
        output = self.root / "work" / "owned" / ".." / "escaped"

        result = self.run_role_session(output_directory=output)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("output", result.stderr.lower())
