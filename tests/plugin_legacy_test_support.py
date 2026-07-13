from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


SCRIPTS = (
    Path(__file__).resolve().parents[1]
    / "plugins"
    / "codex-orchestration-v2"
    / "skills"
    / "codex-orchestrator-v2"
    / "scripts"
)

import sys

if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from orchestration_config import RoleCatalog, RoleConfig, RoleName
from orchestration_session_types import (
    ArtifactPath,
    SessionEvidence,
    SessionOutcome,
    SessionRequest,
    SessionResult,
    ThreadId,
)


def role_catalog() -> RoleCatalog:
    roles = {
        name: RoleConfig(
            name=name,
            model=f"model-{name.value}",
            reasoning_effort="high",
            sandbox="workspace-write" if name is RoleName.WORKER else "read-only",
            developer_instructions=f"Instructions for {name.value}.",
        )
        for name in RoleName
    }
    return RoleCatalog(
        deep_reasoner=roles[RoleName.DEEP_REASONER],
        worker=roles[RoleName.WORKER],
        runner=roles[RoleName.RUNNER],
        reviewer=roles[RoleName.REVIEWER],
    )


@dataclass(slots=True)  # noqa: MUTABLE_OK
class RecordingInvoker:
    """Deterministic mutable session fake that records sequential requests."""

    reviewer_verdicts: list[str] = field(default_factory=lambda: ["approved"])
    fail_at: int | None = None
    invalid_reviewer: bool = False
    result_padding: int = 0
    requests: list[SessionRequest] = field(default_factory=list)
    requests_results: list[SessionResult] = field(default_factory=list)

    def __call__(self, request: SessionRequest) -> SessionResult:
        self.requests.append(request)
        index = len(self.requests)
        output = Path(request.output_directory)
        output.mkdir(parents=True, exist_ok=True)
        events = output / "events.jsonl"
        diagnostics = output / "diagnostics.log"
        final = output / "final.txt"
        events.write_text(json.dumps({"dispatch": index}) + "\n", encoding="utf-8")
        diagnostics.write_text(f"diagnostic-{index}\n", encoding="utf-8")
        if request.role.name is RoleName.REVIEWER:
            verdict_index = sum(
                item.role.name is RoleName.REVIEWER for item in self.requests
            ) - 1
            if self.invalid_reviewer:
                response = "not-json"
            else:
                verdict = self.reviewer_verdicts[verdict_index]
                response = json.dumps(
                    {
                        "verdict": verdict,
                        "summary": f"summary-{index}",
                        "findings": [f"finding-{index}"],
                    }
                )
        else:
            response = f"{request.role.name.value.upper()}_RESULT_{index}" + ("X" * self.result_padding)
        final.write_text(response + "\n", encoding="utf-8")
        valid = index != self.fail_at
        result = SessionResult(
            role=request.role,
            outcome=SessionOutcome.SUCCESS if valid else SessionOutcome.CHILD_FAILED,
            valid=valid,
            exit_code=0 if valid else 7,
            evidence=SessionEvidence(
                thread_id=ThreadId(f"thread-{index}"),
                model=request.role.model,
                reasoning_effort=request.role.reasoning_effort,
                sandbox=request.role.sandbox,
                completion="task_complete" if valid else "turn_aborted",
                events=ArtifactPath(events),
                diagnostics=ArtifactPath(diagnostics),
                final=ArtifactPath(final),
                source_rollout=ArtifactPath(output / "rollout.jsonl"),
                started_at=f"2026-07-13T00:00:{index * 2:02d}Z",
                completed_at=f"2026-07-13T00:00:{index * 2 + 1:02d}Z",
                output_schema=request.output_schema,
            ),
        )
        self.requests_results.append(result)
        return result
