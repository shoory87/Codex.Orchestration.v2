"""PowerShell legacy route semantics implemented by the packaged Python core."""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TypedDict, assert_never

from orchestration_config import RoleCatalog, RoleName
from orchestration_legacy import LegacyRequest, SessionInvoker, parse_powershell_legacy_route
from orchestration_session_types import (
    OutputDirectory,
    PromptProfile,
    SchemaPath,
    SessionRequest,
    StageContext,
    StageName,
    TaskText,
    TimestampText,
    WorkspacePath,
)


CONTEXT_LIMIT = 12000


class PowerShellLegacySummary(TypedDict):
    success: bool
    base_route: list[str]
    actual_route: list[str]
    recovery_count: int
    failure: str
    workspace: str
    output_directory: str
    events: str
    diagnostics: str
    final: str
    dispatches: str
    route_summary: str


@dataclass(frozen=True, slots=True)
class PowerShellLegacyResult:
    success: bool
    base_route: tuple[str, ...]
    actual_route: tuple[str, ...]
    recovery_count: int
    failure: str
    workspace: Path
    output_directory: Path
    events: Path
    diagnostics: Path
    final: Path
    dispatches: Path
    route_summary: Path
    process_exit_code: int = 0

    def to_summary(self) -> PowerShellLegacySummary:
        return {
            "success": self.success,
            "base_route": list(self.base_route),
            "actual_route": list(self.actual_route),
            "recovery_count": self.recovery_count,
            "failure": self.failure,
            "workspace": str(self.workspace),
            "output_directory": str(self.output_directory),
            "events": str(self.events),
            "diagnostics": str(self.diagnostics),
            "final": str(self.final),
            "dispatches": str(self.dispatches),
            "route_summary": str(self.route_summary),
        }


@dataclass(frozen=True, slots=True)
class _QueuedDispatch:
    role: RoleName
    task: str


@dataclass(frozen=True, slots=True)
class _Review:
    verdict: ReviewVerdict
    summary: str
    findings: tuple[str, ...]


class ReviewVerdict(StrEnum):
    APPROVED = "approved"
    CHANGES_REQUIRED = "changes_required"


def _bounded_context(entries: list[str]) -> str:
    joined = "\n\n".join(entries)
    if len(joined) <= CONTEXT_LIMIT:
        return joined
    headers: list[str] = []
    bodies: list[str] = []
    for entry in entries:
        header, separator, body = entry.partition("\n")
        headers.append(header)
        bodies.append(body if separator else "")
    overhead = len("\n\n".join(headers)) + len(headers)
    quota = max(0, (CONTEXT_LIMIT - overhead) // len(headers))
    return "\n\n".join(
        f"{header}\n{body[:quota]}" for header, body in zip(headers, bodies, strict=True)
    )


def _parse_review(text: str) -> _Review | None:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return None
    if type(value) is not dict or set(value) != {"verdict", "summary", "findings"}:
        return None
    raw_verdict = value["verdict"]
    summary = value["summary"]
    findings = value["findings"]
    try:
        verdict = ReviewVerdict(raw_verdict)
    except (ValueError, TypeError):
        return None
    if type(summary) is not str or not summary.strip() or type(findings) is not list:
        return None
    if not all(type(finding) is str and finding.strip() for finding in findings):
        return None
    return _Review(verdict=verdict, summary=summary, findings=tuple(findings))


def _append_aggregates(result_path: Path, target: Path, label: str, json_only: bool) -> None:
    lines: list[str] = []
    for line in result_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        if json_only:
            try:
                json.loads(line)
            except json.JSONDecodeError:
                continue
            lines.append(line)
        else:
            lines.append(f"[{label}] {line}")
    if lines:
        with target.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write("\n".join(lines) + "\n")


def run_powershell_legacy(
    request: LegacyRequest,
    catalog: RoleCatalog,
    reviewer_schema: Path,
    invoke: SessionInvoker,
) -> PowerShellLegacyResult:
    """Run the aggregate-artifact legacy state machine used by PowerShell."""
    workspace = request.workspace.resolve()
    output = request.output_directory.resolve()
    output.mkdir(parents=True, exist_ok=True)
    events, diagnostics = output / "events.jsonl", output / "diagnostics.log"
    final, dispatches = output / "final.txt", output / "dispatches.jsonl"
    route_summary = output / "route-summary.json"
    for artifact in (events, diagnostics, final, dispatches, route_summary):
        artifact.write_text("", encoding="utf-8")
    base_roles = parse_powershell_legacy_route(request.route)
    queue = [_QueuedDispatch(role=role, task=request.task) for role in base_roles]
    completed_context: list[str] = []
    actual_route: list[str] = []
    role_counts: dict[RoleName, int] = {}
    previous_completed_at: TimestampText | None = None
    recovery_count = 0
    last_nonreviewer = ""
    saw_reviewer = False
    approved = False
    failure = ""
    position = 0
    while position < len(queue):
        queued = queue[position]
        position += 1
        index = position
        count = role_counts.get(queued.role, 0) + 1
        role_counts[queued.role] = count
        name = queued.role.value
        match queued.role:
            case RoleName.REVIEWER:
                is_reviewer = True
            case RoleName.DEEP_REASONER | RoleName.WORKER | RoleName.RUNNER:
                is_reviewer = False
            case unreachable:
                assert_never(unreachable)
        dispatch_name = f"dispatch-{index:02d}-{name}"
        dispatch_output = output / dispatch_name
        result = invoke(
            SessionRequest(
                workspace=WorkspacePath(workspace),
                output_directory=OutputDirectory(dispatch_output),
                role=catalog.get(queued.role),
                stage=StageName(name),
                task=TaskText(queued.task),
                context=StageContext(_bounded_context(completed_context)),
                codex_executable=request.codex_executable,
                output_schema=SchemaPath(reviewer_schema.resolve()) if is_reviewer else None,
                previous_completed_at=previous_completed_at,
                timeout_seconds=request.timeout_seconds,
                prompt_profile=PromptProfile.POWERSHELL_LEGACY,
            )
        )
        actual_route.append(name)
        _append_aggregates(Path(result.evidence.events), events, dispatch_name, True)
        _append_aggregates(Path(result.evidence.diagnostics), diagnostics, dispatch_name, False)
        record = {
            "requested_role": name, "agent_id": f"{name}-{count:02d}",
            "thread_id": result.evidence.thread_id, "model": result.evidence.model,
            "reasoning_effort": result.evidence.reasoning_effort,
            "sandbox": result.evidence.sandbox, "started_at": result.evidence.started_at,
            "completed_at": result.evidence.completed_at, "completion": result.evidence.completion,
            "exit_code": result.exit_code,
            "source_rollout": str(result.evidence.source_rollout or ""),
        }
        with dispatches.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
        if not result.valid:
            failure = f"Role session validation failed for {dispatch_name}."
            break
        previous_completed_at = TimestampText(result.evidence.completed_at)
        role_final = Path(result.evidence.final).read_text(encoding="utf-8").strip()
        completed_context.append(f"Completed {name} result:\n{role_final}")
        if not is_reviewer:
            last_nonreviewer = role_final
            continue
        saw_reviewer = True
        review = _parse_review(role_final)
        if review is None:
            failure = f"Reviewer output violated the required schema for {dispatch_name}."
            break
        match review.verdict:
            case ReviewVerdict.APPROVED:
                approved = True
            case ReviewVerdict.CHANGES_REQUIRED:
                if recovery_count == 1:
                    failure = f"Reviewer requested a second correction for {dispatch_name}."
                    break
                recovery_count = 1
                findings = "\n".join(f"- {finding}" for finding in review.findings)
                correction = (
                    "Correct the implementation after independent review.\n\nOriginal task:\n"
                    f"{request.task}\n\nReviewer summary:\n{review.summary}\n\nReviewer findings:\n{findings}"
                )
                queue.extend((_QueuedDispatch(RoleName.WORKER, correction), _QueuedDispatch(RoleName.REVIEWER, request.task)))
            case unreachable:
                assert_never(unreachable)
    success = not failure and (not saw_reviewer or approved)
    if not success and not failure:
        failure = "Route did not reach a successful terminal state."
    if failure:
        with diagnostics.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(failure + "\n")
    final.write_text(last_nonreviewer if success else "", encoding="utf-8")
    route_result = PowerShellLegacyResult(
        success, tuple(role.value for role in base_roles), tuple(actual_route), recovery_count,
        failure, workspace, output, events, diagnostics, final, dispatches, route_summary,
    )
    route_summary.write_text(json.dumps(route_result.to_summary(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return route_result
