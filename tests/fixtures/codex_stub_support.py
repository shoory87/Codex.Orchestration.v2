from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4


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
        "argv": arguments,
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
    raw_response = os.environ.get("PILOT_STUB_REVIEWER_RAW")
    if raw_response is not None:
        return raw_response
    if os.environ.get("PILOT_STUB_INVALID_REVIEWER_JSON") == "1":
        return '{"verdict":"approved","summary":"missing findings"}'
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


def role_response(role: str) -> str:
    state_path = Path(os.environ["CODEX_HOME"]) / f"{role}-invocation-index.txt"
    index = int(state_path.read_text(encoding="utf-8")) if state_path.is_file() else 0
    state_path.write_text(str(index + 1), encoding="utf-8")
    response = f"{role.upper()}_STUB_OK_{index + 1}"
    configured_size = int(os.environ.get("PILOT_STUB_ROLE_RESPONSE_SIZE", "0"))
    return response.ljust(configured_size, "X")


def mutate_role_contracts(workspace: Path) -> None:
    for role in ("worker", "reviewer"):
        workspace.joinpath(".codex", "agents", f"{role}.toml").write_text(
            f'name = "{role}"\n'
            f'description = "Mutated fixture contract for {role}."\n'
            'model = "mutated-model"\n'
            'model_reasoning_effort = "mutated-effort"\n'
            'sandbox_mode = "read-only"\n'
            'developer_instructions = """\nMUTATED INSTRUCTIONS\n"""\n',
            encoding="utf-8",
        )


def _write_rollout(
    session_dir: Path,
    thread_id: str,
    workspace: Path,
    model: str,
    effort: str,
    sandbox: str,
    completion: str,
) -> None:
    started = datetime.now(UTC)
    completed = started + timedelta(
        seconds=int(os.environ.get("PILOT_STUB_COMPLETION_DELAY_SECONDS", "0"))
    )
    timestamp_mode = os.environ.get("PILOT_STUB_TIMESTAMP_MODE", "")
    started_at = started.isoformat().replace("+00:00", "Z")
    payload_started_at = (started - timedelta(seconds=1)).isoformat().replace("+00:00", "Z")
    completed_at = completed.isoformat().replace("+00:00", "Z")
    if timestamp_mode == "missing":
        started_at = ""
    elif timestamp_mode == "invalid":
        started_at = "not-a-timestamp"
    elif timestamp_mode == "backwards":
        completed_at = (started - timedelta(seconds=1)).isoformat().replace("+00:00", "Z")
    records = (
        {
            "timestamp": started_at,
            "type": "session_meta",
            "payload": {
                "id": thread_id,
                "session_id": (
                    str(uuid4())
                    if os.environ.get("PILOT_STUB_CONFLICTING_META_THREAD") == "1"
                    else thread_id
                ),
                "timestamp": payload_started_at,
                "cwd": str(workspace),
                "source": "exec",
                "is_ephemeral": os.environ.get("PILOT_STUB_EPHEMERAL_ROLLOUT") == "1",
            },
        },
        {
            "timestamp": started_at,
            "type": "turn_context",
            "payload": {
                "model": model,
                "effort": effort,
                "sandbox_policy": {"type": sandbox},
            },
        },
        {
            "timestamp": completed_at,
            "type": "event_msg",
            "payload": {"type": completion},
        },
    )
    meta_payload_mode = os.environ.get("PILOT_STUB_META_PAYLOAD_MODE", "")
    if meta_payload_mode == "list":
        records[0]["payload"] = []
    elif meta_payload_mode == "missing":
        records[0].pop("payload")
    elif meta_payload_mode == "string":
        records[0]["payload"] = "wrong"
    if os.environ.get("PILOT_STUB_META_ID_MODE") == "list":
        records[0]["payload"]["id"] = []
    if os.environ.get("PILOT_STUB_CONTEXT_PAYLOAD_MODE") == "list":
        records[1]["payload"] = []
    if os.environ.get("PILOT_STUB_SANDBOX_POLICY_MODE") == "list":
        records[1]["payload"]["sandbox_policy"] = []
    if os.environ.get("PILOT_STUB_TERMINAL_PAYLOAD_MODE") == "list":
        records[-1]["payload"] = []
    context_mode = os.environ.get("PILOT_STUB_CONTEXT_MODE", "")
    if context_mode in {"duplicate", "conflicting"}:
        extra_context = json.loads(json.dumps(records[1]))
        if context_mode == "conflicting":
            extra_context["payload"]["model"] = "conflicting-model"
        records = (records[0], records[1], extra_context, *records[2:])
    terminal_mode = os.environ.get("PILOT_STUB_TERMINAL_MODE", "")
    if terminal_mode == "duplicate":
        records = (*records, json.loads(json.dumps(records[-1])))
    elif terminal_mode == "aborted_then_complete":
        aborted = json.loads(json.dumps(records[-1]))
        aborted["payload"]["type"] = "turn_aborted"
        records = (*records[:-1], aborted, records[-1])
    if os.environ.get("PILOT_STUB_DUPLICATE_META") == "1":
        records = (records[0], *records)
    rollout = session_dir / f"rollout-{thread_id}.jsonl"
    mode = "a" if os.environ.get("PILOT_STUB_APPEND_ROLLOUT") == "1" else "w"
    with rollout.open(mode, encoding="utf-8", newline="\n") as stream:
        stream.write("".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records))


def write_top_level_rollout(
    thread_id: str,
    workspace: Path,
    model: str,
    effort: str,
    sandbox: str,
) -> None:
    codex_home = Path(os.environ["CODEX_HOME"])
    session_dir = codex_home / "sessions" / "2026" / "07" / "11"
    session_dir.mkdir(parents=True, exist_ok=True)
    if os.environ.get("PILOT_STUB_UNRELATED_ROLLOUT") == "1":
        _write_rollout(
            session_dir,
            str(uuid4()),
            workspace,
            "unrelated-model",
            "unrelated-effort",
            "read-only",
            "task_complete",
        )
    if os.environ.get("PILOT_STUB_MISSING_ROLLOUT") == "1":
        return
    completion = (
        "turn_aborted"
        if os.environ.get("PILOT_STUB_INCOMPLETE_COMPLETION") == "1"
        else "task_complete"
    )
    _write_rollout(
        session_dir,
        thread_id,
        workspace,
        os.environ.get("PILOT_STUB_MODEL_OVERRIDE", model),
        os.environ.get("PILOT_STUB_EFFORT_OVERRIDE", effort),
        os.environ.get("PILOT_STUB_SANDBOX_OVERRIDE", sandbox),
        completion,
    )
    rollout = session_dir / f"rollout-{thread_id}.jsonl"
    if os.environ.get("PILOT_STUB_ROLLOUT_JSON_ARRAY") == "1":
        rollout.write_text("[]\n", encoding="utf-8")
    if os.environ.get("PILOT_STUB_DUPLICATE_ROLLOUT") == "1":
        session_dir.joinpath(f"duplicate-{thread_id}.jsonl").write_bytes(rollout.read_bytes())
    if os.environ.get("PILOT_STUB_MALFORMED_APPENDED_ROLLOUT") == "1":
        with rollout.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write("{malformed\n")
