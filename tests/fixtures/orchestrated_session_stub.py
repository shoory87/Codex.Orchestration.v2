# /// script
# requires-python = ">=3.11"
# ///
# ─── How to run ───
# python tests/fixtures/orchestrated_session_stub.py <codex arguments>

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from uuid import uuid4

from codex_stub_support import option_value, reasoning_effort, write_role_capture, write_top_level_rollout
from orchestrated_session_stub_support import stage_document, staged_payload, tamper_prior_artifact


def main() -> int:
    arguments = sys.argv[1:]
    sys.stdin.reconfigure(encoding="utf-8", errors="strict")
    prompt = sys.stdin.read()
    if os.environ.get("ORCH_STUB_HANG_SECONDS"):
        time.sleep(float(os.environ["ORCH_STUB_HANG_SECONDS"]))
    document = stage_document(prompt)
    stage = str(document["stage"])
    workspace = Path(option_value(arguments, "--cd"))
    final = Path(option_value(arguments, "--output-last-message"))
    final.parent.mkdir(parents=True, exist_ok=True)
    final.write_text(staged_payload(document) + "\n", encoding="utf-8")
    final.parent.joinpath("captured-prompt.txt").write_text(prompt, encoding="utf-8")
    write_role_capture(arguments, final)
    tamper_prior_artifact(final.parent, stage)
    thread_id = str(uuid4())
    print(json.dumps({"type": "thread.started", "thread_id": thread_id}))
    print(json.dumps({"type": "turn.completed"}))
    write_top_level_rollout(
        thread_id,
        workspace,
        option_value(arguments, "--model"),
        reasoning_effort(arguments),
        option_value(arguments, "--sandbox"),
    )
    return int(os.environ.get("ORCH_STUB_EXIT_CODE", "0"))


if __name__ == "__main__":
    raise SystemExit(main())
