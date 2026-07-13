from __future__ import annotations

import json
import os
import subprocess
import time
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
    *,
    suffix: str = "",
) -> Path:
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
    rollout_thread_id: str | int = thread_id
    if os.environ.get("PILOT_STUB_NUMERIC_ROLLOUT_THREAD_ID") == "1":
        rollout_thread_id = int(thread_id)
    rollout_workspace = os.environ.get("PILOT_STUB_ROLLOUT_CWD", str(workspace))
    records = [
        {
            "timestamp": started_at,
            "type": "session_meta",
            "payload": {
                "id": rollout_thread_id,
                "session_id": (
                    rollout_thread_id
                    if os.environ.get("PILOT_STUB_NUMERIC_ROLLOUT_THREAD_ID") == "1"
                    else os.environ.get("PILOT_STUB_SESSION_ID", thread_id)
                ),
                "timestamp": payload_started_at,
                "cwd": rollout_workspace,
                "source": "exec",
                "is_ephemeral": False,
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
    ]
    if os.environ.get("PILOT_STUB_ROLLOUT_COMPLETION_BEFORE_CONTEXT") == "1":
        records[1], records[2] = records[2], records[1]
    rollout = session_dir / f"rollout-{thread_id}{suffix}.jsonl"
    rollout.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
        encoding="utf-8",
    )
    return rollout


def hold_rollout_lock(path: Path) -> None:
    """Keep a fresh rollout exclusively open until the test cleanup terminates it."""
    ready_path = path.with_name(f"{path.name}.lock-ready")
    pid_path = path.with_name(f"{path.name}.lock-pid")
    command = (
        "$stream = [System.IO.FileStream]::new("
        "$env:PILOT_STUB_LOCK_PATH, "
        "[System.IO.FileMode]::Open, "
        "[System.IO.FileAccess]::Read, "
        "[System.IO.FileShare]::None); "
        "[System.IO.File]::WriteAllText($env:PILOT_STUB_LOCK_READY, 'ready'); "
        "Start-Sleep -Seconds 30; "
        "$stream.Dispose()"
    )
    environment = os.environ.copy()
    environment["PILOT_STUB_LOCK_PATH"] = str(path)
    environment["PILOT_STUB_LOCK_READY"] = str(ready_path)
    process = subprocess.Popen(
        (
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-WindowStyle",
            "Hidden",
            "-Command",
            command,
        ),
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    pid_path.write_text(str(process.pid), encoding="utf-8")
    for _ in range(100):
        if ready_path.is_file():
            return
        if process.poll() is not None:
            raise RuntimeError("rollout lock helper stopped before acquiring its lock")
        time.sleep(0.01)
    process.terminate()
    raise RuntimeError("rollout lock helper did not acquire its lock")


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
        unrelated_rollout = _write_rollout(
            session_dir,
            str(uuid4()),
            workspace,
            "unrelated-model",
            "unrelated-effort",
            "read-only",
            "task_complete",
        )
        if os.environ.get("PILOT_STUB_UNRELATED_LOCKED_ROLLOUT") == "1":
            hold_rollout_lock(unrelated_rollout)
    if os.environ.get("PILOT_STUB_MISSING_ROLLOUT") == "1":
        return
    completion = (
        "turn_aborted"
        if os.environ.get("PILOT_STUB_INCOMPLETE_COMPLETION") == "1"
        else "task_complete"
    )
    target_rollout = _write_rollout(
        session_dir,
        thread_id,
        workspace,
        os.environ.get("PILOT_STUB_MODEL_OVERRIDE", model),
        os.environ.get("PILOT_STUB_EFFORT_OVERRIDE", effort),
        os.environ.get("PILOT_STUB_SANDBOX_OVERRIDE", sandbox),
        completion,
    )
    if os.environ.get("PILOT_STUB_TARGET_LOCKED_ROLLOUT") == "1":
        hold_rollout_lock(target_rollout)
    if os.environ.get("PILOT_STUB_DUPLICATE_MATCHING_ROLLOUT") == "1":
        _write_rollout(
            session_dir,
            thread_id,
            workspace,
            os.environ.get("PILOT_STUB_MODEL_OVERRIDE", model),
            os.environ.get("PILOT_STUB_EFFORT_OVERRIDE", effort),
            os.environ.get("PILOT_STUB_SANDBOX_OVERRIDE", sandbox),
            completion,
            suffix="-duplicate",
        )
