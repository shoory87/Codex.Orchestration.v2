from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4


def option(arguments: list[str], name: str) -> str:
    return arguments[arguments.index(name) + 1]


def effort(arguments: list[str]) -> str:
    value = option(arguments, "-c")
    return value.partition("=")[2].strip('"')


def write_rollout(arguments: list[str], thread_id: str) -> None:
    root = Path(os.environ["CODEX_HOME"]) / "sessions" / "2026" / "07" / "13"
    root.mkdir(parents=True, exist_ok=True)
    started = datetime.now(UTC)
    completed = started + timedelta(microseconds=1)
    records = (
        {
            "timestamp": started.isoformat().replace("+00:00", "Z"),
            "type": "session_meta",
            "payload": {
                "id": thread_id,
                "session_id": thread_id,
                "timestamp": started.isoformat().replace("+00:00", "Z"),
                "cwd": option(arguments, "--cd"),
                "source": "exec",
                "is_ephemeral": False,
            },
        },
        {
            "timestamp": started.isoformat().replace("+00:00", "Z"),
            "type": "turn_context",
            "payload": {
                "model": option(arguments, "--model"),
                "effort": effort(arguments),
                "sandbox_policy": {"type": option(arguments, "--sandbox")},
            },
        },
        {
            "timestamp": completed.isoformat().replace("+00:00", "Z"),
            "type": "event_msg",
            "payload": {"type": "task_complete"},
        },
    )
    root.joinpath(f"rollout-{thread_id}.jsonl").write_text(
        "".join(json.dumps(item) + "\n" for item in records), encoding="utf-8"
    )


def main() -> int:
    arguments = sys.argv[1:]
    capture = os.environ.get("CAPTURE")
    if capture is not None:
        Path(capture).write_text(json.dumps(arguments), encoding="utf-8")
    sys.stdin.reconfigure(encoding="utf-8", errors="strict")
    prompt = sys.stdin.read()
    final = Path(option(arguments, "--output-last-message"))
    final.parent.mkdir(parents=True, exist_ok=True)
    final.parent.joinpath("captured-prompt.txt").write_text(prompt, encoding="utf-8")
    if "Stage task:\n" not in prompt:
        final.write_text("LEGACY_STUB_OK\n", encoding="utf-8")
        return int(os.environ.get("RUNTIME_STUB_EXIT", "0"))
    document = json.loads(prompt.split("Stage task:\n", 1)[1].split("\n\nStage context:", 1)[0])
    stage = str(document["stage"])
    fixture = {
        "initial_plan": "initial_plan",
        "research": "research",
        "implementation_plan": "implementation_plan",
        "worker_attempt_1": "worker_result",
        "reviewer_attempt_1": "reviewer_result",
        "worker_attempt_2": "worker_result",
        "reviewer_attempt_2": "reviewer_result",
        "final_report": "final_report",
    }[stage]
    payload = json.loads(
        Path(__file__).with_name("canonical").joinpath(f"{fixture}.json").read_text(encoding="utf-8")
    )
    if stage == "initial_plan":
        payload["research_scope"] = document["inputs"]["research_scope"]
    if stage == "reviewer_attempt_1" and os.environ.get("RUNTIME_STUB_RECOVER") == "1":
        payload["verdict"] = "changes_required"
        payload["required_fixes"] = ["Apply one bounded correction."]
    if stage == "final_report" and os.environ.get("RUNTIME_STUB_FINAL_BLOCKED") == "1":
        payload["status"] = "blocked"
    final.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")
    thread_id = str(uuid4())
    print(json.dumps({"type": "thread.started", "thread_id": thread_id}))
    print(json.dumps({"type": "turn.completed"}))
    write_rollout(arguments, thread_id)
    return int(os.environ.get("RUNTIME_STUB_EXIT", "0"))


if __name__ == "__main__":
    raise SystemExit(main())
