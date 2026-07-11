from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path


def option_value(arguments: list[str], name: str) -> str:
    index = arguments.index(name)
    return arguments[index + 1]


def reasoning_effort(arguments: list[str]) -> str:
    for index, argument in enumerate(arguments[:-1]):
        if argument != "-c":
            continue
        key, separator, value = arguments[index + 1].partition("=")
        if key == "model_reasoning_effort" and separator:
            return value.strip('"')
    return ""


def write_role_capture(arguments: list[str], final_path: Path) -> None:
    output_directory = final_path.parent
    captured_arguments = {
        "model": option_value(arguments, "--model"),
        "reasoning_effort": reasoning_effort(arguments),
        "sandbox": option_value(arguments, "--sandbox"),
        "ignore_user_config": "--ignore-user-config" in arguments,
        "strict_config": "--strict-config" in arguments,
        "color": option_value(arguments, "--color"),
        "output_schema": (
            option_value(arguments, "--output-schema")
            if "--output-schema" in arguments
            else ""
        ),
        "output_last_message": str(final_path),
    }
    protected_names = (
        "CODEX_INTERNAL_ORIGINATOR_OVERRIDE",
        "CODEX_THREAD_ID",
        "CODEX_PERMISSION_PROFILE",
    )
    captured_environment = {
        f"{name}_PRESENT": name in os.environ for name in protected_names
    }
    output_directory.joinpath("captured-arguments.json").write_text(
        json.dumps(captured_arguments, ensure_ascii=False),
        encoding="utf-8",
    )
    output_directory.joinpath("captured-environment.json").write_text(
        json.dumps(captured_environment, ensure_ascii=False),
        encoding="utf-8",
    )


def reviewer_response() -> str:
    configured = os.environ.get("PILOT_STUB_REVIEWER_VERDICTS", "approved")
    verdicts = tuple(value.strip() for value in configured.split(",") if value.strip())
    state_path = Path(os.environ["CODEX_HOME"]) / "reviewer-verdict-index.txt"
    index = int(state_path.read_text(encoding="utf-8")) if state_path.is_file() else 0
    state_path.write_text(str(index + 1), encoding="utf-8")
    verdict = verdicts[min(index, len(verdicts) - 1)]
    response = {
        "verdict": verdict,
        "summary": f"Stub reviewer verdict: {verdict}.",
        "findings": ["Apply the requested correction."] if verdict == "changes_required" else [],
    }
    return json.dumps(response, ensure_ascii=False)


def write_top_level_rollout(
    thread_id: str,
    workspace: Path,
    model: str,
    effort: str,
    sandbox: str,
) -> None:
    if os.environ.get("PILOT_STUB_MISSING_ROLLOUT") == "1":
        return
    codex_home = Path(os.environ["CODEX_HOME"])
    session_dir = codex_home / "sessions" / "2026" / "07" / "11"
    session_dir.mkdir(parents=True, exist_ok=True)
    actual_model = os.environ.get("PILOT_STUB_MODEL_OVERRIDE", model)
    actual_effort = os.environ.get("PILOT_STUB_EFFORT_OVERRIDE", effort)
    actual_sandbox = os.environ.get("PILOT_STUB_SANDBOX_OVERRIDE", sandbox)
    timestamp = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    completion = (
        "turn_aborted"
        if os.environ.get("PILOT_STUB_INCOMPLETE_COMPLETION") == "1"
        else "task_complete"
    )
    records = (
        {
            "timestamp": timestamp,
            "type": "session_meta",
            "payload": {
                "id": thread_id,
                "session_id": thread_id,
                "timestamp": timestamp,
                "cwd": str(workspace),
                "source": "exec",
                "is_ephemeral": False,
            },
        },
        {
            "timestamp": timestamp,
            "type": "turn_context",
            "payload": {
                "model": actual_model,
                "effort": actual_effort,
                "sandbox_policy": {"type": actual_sandbox},
            },
        },
        {
            "timestamp": timestamp,
            "type": "event_msg",
            "payload": {"type": completion},
        },
    )
    rollout = session_dir / f"rollout-{thread_id}.jsonl"
    rollout.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
        encoding="utf-8",
    )
