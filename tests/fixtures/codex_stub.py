# /// script
# requires-python = ">=3.11"
# ///
# ─── How to run ───
# python tests/fixtures/codex_stub.py <codex arguments>

from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4


from codex_stub_support import (
    option_value,
    reasoning_effort,
    reviewer_response,
    role_response,
    mutate_role_contracts,
    write_role_capture,
    write_top_level_rollout,
)
from pilot_case_stub import (
    case_final_response,
    case_number,
    requested_case_roles,
    write_case_workspace,
)
from pilot_event_stub import case_process_events
from pilot_adversarial_stub import write_adversarial_case


MODEL_BY_ROLE = {
    "deep-reasoner": ("gpt-5.6-sol", "xhigh", "read-only"),
    "worker": ("gpt-5.6-terra", "medium", "workspace-write"),
    "runner": ("gpt-5.6-luna", "low", "read-only"),
    "reviewer": ("gpt-5.6-terra", "high", "read-only"),
}


def requested_roles(prompt: str) -> tuple[str, ...]:
    if "Use $codex-orchestrator" not in prompt:
        return ()
    return requested_case_roles(prompt)


def write_child_rollout(parent_id: str, role: str, workspace: Path, position: int) -> None:
    codex_home = Path(os.environ["CODEX_HOME"])
    session_dir = codex_home / "sessions" / "2026" / "07" / "11"
    session_dir.mkdir(parents=True, exist_ok=True)
    child_id = str(uuid4())
    model, effort, sandbox = MODEL_BY_ROLE[role]
    model = os.environ.get("PILOT_STUB_MODEL_OVERRIDE", model)
    effort = os.environ.get("PILOT_STUB_EFFORT_OVERRIDE", effort)
    sandbox = os.environ.get("PILOT_STUB_SANDBOX_OVERRIDE", sandbox)
    created = datetime.now(UTC) + timedelta(seconds=position)
    timestamp = created.isoformat().replace("+00:00", "Z")
    payload_timestamp = (created - timedelta(seconds=1)).isoformat().replace("+00:00", "Z")
    role_in_path = os.environ.get("PILOT_STUB_ROLE_IN_PATH") == "1"
    records = (
        {
            "timestamp": timestamp,
            "type": "session_meta",
            "payload": {
                "id": child_id,
                "session_id": child_id,
                "timestamp": payload_timestamp,
                "cwd": str(workspace),
                "source": {
                    "subagent": {
                        "thread_spawn": {
                            "parent_thread_id": parent_id,
                            "agent_role": None if role_in_path else role,
                            "agent_path": f"/root/{role}" if role_in_path else role,
                        }
                    }
                },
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
    rollout = session_dir / f"rollout-{child_id}.jsonl"
    rollout.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
        encoding="utf-8",
    )


def main() -> int:
    arguments = sys.argv[1:]
    if arguments[:2] == ["features", "list"]:
        print("multi_agent                          stable             true")
        return 0
    if not arguments or arguments[0] != "exec":
        print("unsupported stub command", file=sys.stderr)
        return 2

    sys.stdin.reconfigure(encoding="utf-8", errors="strict")
    prompt = sys.stdin.read()
    workspace = Path(option_value(arguments, "--cd"))
    final_path = Path(option_value(arguments, "--output-last-message"))
    final_path.parent.mkdir(parents=True, exist_ok=True)
    is_role_session = "--ignore-user-config" in arguments
    final_path.parent.joinpath("captured-invocation.json").write_text(
        json.dumps(
            {
                "model": option_value(arguments, "--model") if "--model" in arguments else "",
                "reasoning_effort": reasoning_effort(arguments),
                "sandbox": option_value(arguments, "--sandbox") if "--sandbox" in arguments else "",
                "role_session": is_role_session,
            }
        ),
        encoding="utf-8",
    )
    role = ""
    if is_role_session:
        effort = reasoning_effort(arguments)
        role = next(
            name
            for name, (model, configured_effort, sandbox) in MODEL_BY_ROLE.items()
            if model == option_value(arguments, "--model")
            and configured_effort == effort
            and sandbox == option_value(arguments, "--sandbox")
        )
        if role == "worker" and os.environ.get("PILOT_STUB_MUTATE_ROLE_CONTRACTS") == "1":
            mutate_role_contracts(workspace)
    if os.environ.get("PILOT_STUB_OMIT_FINAL") != "1":
        if os.environ.get("PILOT_STUB_EMPTY_FINAL") == "1":
            final_response = "   \n"
        elif is_role_session and "--output-schema" in arguments:
            final_response = reviewer_response() + "\n"
        elif is_role_session:
            final_response = (
                case_final_response(prompt, workspace)
                if case_number(prompt)
                else role_response(role)
            ) + "\n"
        else:
            final_response = case_final_response(prompt, workspace) + "\n"
        final_path.write_text(final_response, encoding="utf-8")
    (final_path.parent / "captured-prompt.txt").write_text(prompt, encoding="utf-8")

    if is_role_session:
        write_role_capture(arguments, final_path)

    if os.environ.get("PILOT_STUB_DIAGNOSTIC") == "1":
        print("stub diagnostic", file=sys.stderr)

    parent_id = os.environ.get("PILOT_STUB_THREAD_ID", str(uuid4()))
    if os.environ.get("PILOT_STUB_INVALID_JSON") == "1":
        print("not-json")
    else:
        thread_event = {"type": "thread.started"}
        if os.environ.get("PILOT_STUB_OMIT_THREAD_ID") != "1":
            thread_event["thread_id"] = parent_id
        print(json.dumps(thread_event))
        for event in case_process_events(prompt, is_role_session=is_role_session, role=role):
            print(json.dumps(event))
        print(json.dumps({"type": "turn.completed"}))

    if is_role_session:
        write_top_level_rollout(
            parent_id,
            workspace,
            option_value(arguments, "--model"),
            reasoning_effort(arguments),
            option_value(arguments, "--sandbox"),
        )

    if not is_role_session or role == "worker":
        write_case_workspace(prompt, workspace)
        write_adversarial_case(workspace)

    if os.environ.get("PILOT_STUB_TRACKED_CHANGE") == "1":
        with workspace.joinpath("README.md").open("a", encoding="utf-8") as handle:
            handle.write("\nstub change\n")

    if os.environ.get("PILOT_STUB_OMIT_TELEMETRY") != "1":
        roles = list(requested_roles(prompt))
        if os.environ.get("PILOT_STUB_REVERSE_ROLES") == "1":
            roles.reverse()
        for position, role in enumerate(roles):
            write_child_rollout(parent_id, role, workspace, position)

    return int(os.environ.get("PILOT_STUB_EXIT_CODE", "0"))


if __name__ == "__main__":
    raise SystemExit(main())
