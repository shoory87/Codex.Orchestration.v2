from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path


FIXTURES = Path(__file__).parent / "orchestrated" / "canonical"


@dataclass(frozen=True, slots=True)
class StubPromptError(Exception):
    reason: str


def stage_document(prompt: str) -> dict[str, str | int | dict]:
    marker = "Stage task:\n"
    context = "\n\nStage context:"
    raw = prompt.split(marker, 1)[1].split(context, 1)[0]
    document = json.loads(raw)
    if not isinstance(document, dict):
        raise StubPromptError("stage prompt must be an object")
    return document


def staged_payload(document: dict[str, str | int | dict]) -> str:
    stage = str(document["stage"])
    fixture_name = {
        "initial_plan": "initial_plan",
        "research": "research",
        "implementation_plan": "implementation_plan",
        "worker_attempt_1": "worker_result",
        "reviewer_attempt_1": "reviewer_result",
        "worker_attempt_2": "worker_result",
        "reviewer_attempt_2": "reviewer_result",
        "final_report": "final_report",
    }[stage]
    malformed = os.environ.get("ORCH_STUB_MALFORMED_STAGE")
    if malformed == stage:
        return "{}"
    payload = json.loads((FIXTURES / f"{fixture_name}.json").read_text(encoding="utf-8"))
    if stage.startswith("reviewer_attempt"):
        verdict = _reviewer_verdict()
        payload["verdict"] = verdict
        required_fix = os.environ.get("ORCH_STUB_REQUIRED_FIX", "Add the missing regression coverage.")
        payload["required_fixes"] = [required_fix] if verdict == "changes_required" else []
        if os.environ.get("ORCH_STUB_EMPTY_FIXES") == "1":
            payload["required_fixes"] = []
    if stage.startswith("worker_attempt") and os.environ.get("ORCH_STUB_WORKER_STATUS"):
        payload["status"] = os.environ["ORCH_STUB_WORKER_STATUS"]
    if stage == "final_report" and os.environ.get("ORCH_STUB_FINAL_BLOCKED") == "1":
        payload["status"] = "blocked"
    return json.dumps(payload, ensure_ascii=False)


def _reviewer_verdict() -> str:
    values = tuple(
        value.strip()
        for value in os.environ.get("ORCH_STUB_REVIEWS", "approved").split(",")
        if value.strip()
    )
    index_path = Path(os.environ["CODEX_HOME"]) / "orchestrated-review-index.txt"
    index = int(index_path.read_text(encoding="utf-8")) if index_path.is_file() else 0
    index_path.write_text(str(index + 1), encoding="utf-8")
    return values[min(index, len(values) - 1)]


def tamper_prior_artifact(output: Path, stage: str) -> None:
    if not stage.startswith("worker_attempt"):
        return
    if os.environ.get("ORCH_STUB_TAMPER_PRIOR") == "1":
        candidates = sorted(output.parent.glob("stage-01-*/attempt-01.json"))
        if candidates:
            with candidates[0].open("a", encoding="utf-8") as stream:
                stream.write("tampered")
    if os.environ.get("ORCH_STUB_PRECREATE_STAGE") == "1":
        output.parent.joinpath("stage-04-worker-attempt-1").mkdir(exist_ok=True)
    if os.environ.get("ORCH_STUB_PRECREATE_DISPATCH") == "1":
        output.parent.joinpath("dispatch-05").mkdir(exist_ok=True)
