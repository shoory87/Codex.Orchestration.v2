# /// script
# requires-python = ">=3.11"
# ///
# --- How to run ---
# python tests/fixtures/plugin_runtime_codex_stub.py <codex arguments>

from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4


PROTECTED_ENVIRONMENT_NAMES = (
    "CODEX_INTERNAL_ORIGINATOR_OVERRIDE",
    "CODEX_THREAD_ID",
    "CODEX_PERMISSION_PROFILE",
)


def option_value(arguments: list[str], name: str) -> str:
    """Return the value immediately following a required CLI option."""
    return arguments[arguments.index(name) + 1]


def reasoning_effort(arguments: list[str]) -> str:
    """Extract the model reasoning effort from Codex's config override."""
    for index, value in enumerate(arguments[:-1]):
        if value != "-c":
            continue
        key, separator, raw_effort = arguments[index + 1].partition("=")
        if key == "model_reasoning_effort" and separator:
            return raw_effort.strip('"')
    return ""


def reviewer_response() -> str:
    """Return a deterministic reviewer response controlled by fixture environment."""
    if os.environ.get("PLUGIN_STUB_REVIEWER_MALFORMED") == "1":
        return '{"verdict":"approved","summary":"missing findings"}'
    home = Path(os.environ["CODEX_HOME"])
    index_path = home / "reviewer-index.txt"
    index = int(index_path.read_text(encoding="utf-8")) if index_path.is_file() else 0
    index_path.write_text(str(index + 1), encoding="utf-8")
    verdicts = tuple(
        value.strip()
        for value in os.environ.get("PLUGIN_STUB_REVIEWER_VERDICTS", "approved").split(",")
        if value.strip()
    )
    verdict = verdicts[min(index, len(verdicts) - 1)]
    return json.dumps(
        {
            "verdict": verdict,
            "summary": f"Fixture reviewer verdict: {verdict}.",
            "findings": ["Apply the requested correction."] if verdict == "changes_required" else [],
        },
        ensure_ascii=False,
    )


def write_capture(
    *,
    arguments: list[str],
    model: str,
    effort: str,
    sandbox: str,
    final_path: Path,
    thread_id: str,
) -> None:
    """Record the observable child invocation for installed-package assertions."""
    output_schema = option_value(arguments, "--output-schema") if "--output-schema" in arguments else ""
    capture_directory = Path(os.environ["CODEX_HOME"]) / "captures"
    capture_directory.mkdir(parents=True, exist_ok=True)
    capture_path = capture_directory / f"{len(tuple(capture_directory.glob('*.json'))) + 1:02d}.json"
    capture_path.write_text(
        json.dumps(
            {
                "arguments": arguments,
                "model": model,
                "reasoning_effort": effort,
                "sandbox": sandbox,
                "output_schema": output_schema,
                "output_last_message": str(final_path),
                "thread_id": thread_id,
                "interceptor_executable": os.environ.get("PLUGIN_RUNTIME_INTERCEPTED_EXECUTABLE", ""),
                "protected_environment": {
                    name: name in os.environ for name in PROTECTED_ENVIRONMENT_NAMES
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def rollout_records(
    *,
    thread_id: str,
    workspace: Path,
    model: str,
    effort: str,
    sandbox: str,
    timestamp: str,
) -> tuple[dict[str, object], ...]:
    """Build one complete persisted rollout with the supplied actual tuple."""
    return (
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
                "model": model,
                "effort": effort,
                "sandbox_policy": {"type": sandbox},
            },
        },
        {
            "timestamp": timestamp,
            "type": "event_msg",
            "payload": {"type": "task_complete"},
        },
    )


def write_rollout(
    *,
    thread_id: str,
    workspace: Path,
    model: str,
    effort: str,
    sandbox: str,
) -> None:
    """Persist the exact session evidence expected from one fake Codex dispatch."""
    session_dir = Path(os.environ["CODEX_HOME"]) / "sessions" / "2026" / "07" / "13"
    session_dir.mkdir(parents=True, exist_ok=True)
    index_path = Path(os.environ["CODEX_HOME"]) / "rollout-index.txt"
    index = int(index_path.read_text(encoding="utf-8")) if index_path.is_file() else 0
    index_path.write_text(str(index + 1), encoding="utf-8")
    timestamp = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    if os.environ.get("PLUGIN_STUB_TIMELINE_REVERSED") == "1" and index > 0:
        timestamp = "2025-01-01T00:00:00Z"
    actual_model = os.environ.get("PLUGIN_STUB_MODEL_OVERRIDE", model)
    actual_effort = os.environ.get("PLUGIN_STUB_EFFORT_OVERRIDE", effort)
    actual_sandbox = os.environ.get("PLUGIN_STUB_SANDBOX_OVERRIDE", sandbox)
    if os.environ.get("PLUGIN_STUB_TUPLE_MISMATCH") == "1":
        actual_model = "wrong-model"
    records = list(
        rollout_records(
        thread_id=thread_id,
        workspace=workspace,
        model=actual_model,
        effort=actual_effort,
        sandbox=actual_sandbox,
        timestamp=timestamp,
        )
    )
    if os.environ.get("PLUGIN_STUB_DUPLICATE_SESSION_META") == "1":
        records.insert(1, records[0].copy())
    if os.environ.get("PLUGIN_STUB_DUPLICATE_CONTEXT") == "1":
        records.insert(2, records[-2].copy())
    if os.environ.get("PLUGIN_STUB_DUPLICATE_COMPLETION") == "1":
        records.append(records[-1].copy())
    if os.environ.get("PLUGIN_STUB_OUT_OF_ORDER_TIMESTAMP") == "1":
        records[-1] = {**records[-1], "timestamp": "2025-01-01T00:00:00Z"}
    content = "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records).encode("utf-8")
    if os.environ.get("PLUGIN_STUB_MALFORMED_ROLLOUT") == "1":
        content += b"not-json\n"
    if os.environ.get("PLUGIN_STUB_INVALID_UTF8_ROLLOUT") == "1":
        content += b"\xff\n"
    if os.environ.get("PLUGIN_STUB_OVERSIZED_LINE") == "1":
        content += (
            b'{"timestamp":"2026-07-13T00:00:00Z","type":"event_msg","payload":{"type":"note","text":"'
            + b"x" * (1024 * 1024)
            + b'"}}\n'
        )
    if os.environ.get("PLUGIN_STUB_OVERSIZED_TOTAL") == "1":
        line = (
            b'{"timestamp":"2026-07-13T00:00:00Z","type":"event_msg","payload":{"type":"note","text":"'
            + b"x" * (512 * 1024)
            + b'"}}\n'
        )
        content += line * 17
    if os.environ.get("PLUGIN_STUB_EXCESSIVE_RECORDS") == "1":
        content += b'{"timestamp":"2026-07-13T00:00:00Z","type":"event_msg","payload":{"type":"note"}}\n' * 4096
    session_dir.joinpath(f"rollout-{thread_id}.jsonl").write_bytes(content)


def write_unrelated_rollout(workspace: Path) -> None:
    """Write a fresh but unrelated rollout to prove identity checks are exact."""
    if os.environ.get("PLUGIN_STUB_UNRELATED_ROLLOUT") != "1":
        return
    write_rollout(
        thread_id=str(uuid4()),
        workspace=workspace,
        model="unrelated-model",
        effort="unrelated-effort",
        sandbox="read-only",
    )


def main() -> int:
    """Emulate a single successful Codex exec invocation with persisted evidence."""
    arguments = sys.argv[1:]
    if not arguments or arguments[0] != "exec":
        print("unsupported stub command", file=sys.stderr)
        return 2
    workspace = Path(option_value(arguments, "--cd"))
    final_path = Path(option_value(arguments, "--output-last-message"))
    final_path.parent.mkdir(parents=True, exist_ok=True)
    model = option_value(arguments, "--model")
    effort = reasoning_effort(arguments)
    sandbox = option_value(arguments, "--sandbox")
    is_reviewer = "--output-schema" in arguments
    thread_id = os.environ.get("PLUGIN_STUB_THREAD_ID", str(uuid4()))
    write_capture(
        arguments=arguments,
        model=model,
        effort=effort,
        sandbox=sandbox,
        final_path=final_path,
        thread_id=thread_id,
    )
    if os.environ.get("PLUGIN_STUB_OMIT_FINAL") != "1":
        response = " \t\n" if os.environ.get("PLUGIN_STUB_BLANK_FINAL") == "1" else (
            reviewer_response() if is_reviewer else "FIXTURE_ROLE_OK"
        )
        final_path.write_text(response + "\n", encoding="utf-8")
    if os.environ.get("PLUGIN_STUB_INVALID_EVENT_JSON") == "1":
        print("not-json")
    elif os.environ.get("PLUGIN_STUB_OMIT_THREAD_STARTED") != "1":
        event_thread_id = os.environ.get("PLUGIN_STUB_EVENT_THREAD_ID", thread_id)
        print(json.dumps({"type": "thread.started", "thread_id": event_thread_id}))
        if os.environ.get("PLUGIN_STUB_DUPLICATE_THREAD_STARTED") == "1":
            print(json.dumps({"type": "thread.started", "thread_id": event_thread_id}))
    if os.environ.get("PLUGIN_STUB_OMIT_TURN_COMPLETED") != "1":
        completed = {"type": "turn.completed"}
        if os.environ.get("PLUGIN_STUB_OMIT_COMPLETED_THREAD_ID") != "1":
            completed["thread_id"] = os.environ.get("PLUGIN_STUB_COMPLETED_THREAD_ID", thread_id)
        print(json.dumps(completed))
        if os.environ.get("PLUGIN_STUB_DUPLICATE_TURN_COMPLETED") == "1":
            print(json.dumps(completed))
    if os.environ.get("PLUGIN_STUB_EVENT_AFTER_TURN_COMPLETED") == "1":
        print(json.dumps({"type": "item.completed", "thread_id": thread_id}))
    if os.environ.get("PLUGIN_STUB_MISSING_ROLLOUT") != "1":
        write_rollout(
            thread_id=thread_id,
            workspace=workspace,
            model=model,
            effort=effort,
            sandbox=sandbox,
        )
    write_unrelated_rollout(workspace)
    return int(os.environ.get("PLUGIN_STUB_EXIT_CODE", "0"))


if __name__ == "__main__":
    raise SystemExit(main())
