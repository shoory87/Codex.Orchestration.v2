from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Final

from _runtime_contract import load_roles, reviewer_schema_path
from _runtime_dispatch import invoke_role
from _runtime_paths import (
    ArtifactPaths,
    RuntimeContractError,
    failure_artifacts,
    initialize_artifacts,
    safe_external_session_root,
    safe_existing_directory,
    trusted_codex_executable,
    write_safe_text,
)
from _runtime_route_helpers import bounded_context, correction_task, dispatch_record, review_output


ROUTES: Final[dict[str, tuple[str, ...]]] = {
    "runner": ("runner",),
    "worker,reviewer": ("worker", "reviewer"),
    "deep-reasoner,worker,reviewer": ("deep-reasoner", "worker", "reviewer"),
}
def _summary(
    artifacts: ArtifactPaths,
    *,
    success: bool,
    base_route: tuple[str, ...],
    actual_route: list[str],
    recovery_count: int,
    failure: str,
    workspace: Path,
) -> dict[str, object]:
    return {
        "success": success,
        "base_route": list(base_route),
        "actual_route": actual_route,
        "recovery_count": recovery_count,
        "failure": failure,
        "workspace": str(workspace),
        "output_directory": str(artifacts.output_directory),
        "events": str(artifacts.events),
        "diagnostics": str(artifacts.diagnostics),
        "final": str(artifacts.final),
        "dispatches": str(artifacts.dispatches),
        "route_summary": str(artifacts.route_summary),
    }


def _persist(
    artifacts: ArtifactPaths,
    *,
    events: list[dict[str, object]],
    diagnostics: list[str],
    dispatches: list[dict[str, object]],
    aggregate_final: str,
    summary: dict[str, object],
) -> dict[str, object]:
    write_safe_text(
        artifacts.events,
        "Events",
        "".join(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n" for event in events),
    )
    write_safe_text(artifacts.diagnostics, "Diagnostics", "\n".join(diagnostics) + ("\n" if diagnostics else ""))
    write_safe_text(
        artifacts.dispatches,
        "Dispatches",
        "".join(json.dumps(dispatch, ensure_ascii=False, separators=(",", ":")) + "\n" for dispatch in dispatches),
    )
    write_safe_text(artifacts.final, "Final response", aggregate_final + ("\n" if aggregate_final else ""))
    write_safe_text(
        artifacts.route_summary,
        "Route summary",
        json.dumps(summary, ensure_ascii=False, separators=(",", ":")) + "\n",
    )
    return summary


def _failed_before_dispatch(
    artifacts: ArtifactPaths,
    *,
    base_route: tuple[str, ...],
    workspace: Path,
    failure: str,
) -> dict[str, object]:
    """Publish a structured failure result without invoking a child role."""
    summary = _summary(
        artifacts,
        success=False,
        base_route=base_route,
        actual_route=[],
        recovery_count=0,
        failure=failure,
        workspace=workspace,
    )
    return _persist(
        artifacts,
        events=[],
        diagnostics=[failure],
        dispatches=[],
        aggregate_final="",
        summary=summary,
    )


def run_route(
    workspace: Path, route_text: str, task: str, output_directory: Path, role_config: Path | None
) -> dict[str, object]:
    """Execute one supported route and publish only validated aggregate evidence."""
    base_route = ROUTES.get(route_text, ())
    try:
        safe_workspace = safe_existing_directory(workspace, "Workspace")
    except RuntimeContractError as error:
        artifacts = failure_artifacts(workspace, output_directory)
        return _failed_before_dispatch(
            artifacts,
            base_route=base_route,
            workspace=workspace,
            failure=str(error),
        )
    try:
        artifacts = initialize_artifacts(safe_workspace, output_directory)
    except RuntimeContractError as error:
        artifacts = failure_artifacts(safe_workspace, output_directory)
        return _failed_before_dispatch(
            artifacts,
            base_route=base_route,
            workspace=safe_workspace,
            failure=str(error),
        )
    if route_text not in ROUTES:
        return _failed_before_dispatch(
            artifacts,
            base_route=base_route,
            workspace=safe_workspace,
            failure=f"Unsupported Codex orchestration route: {route_text!r}",
        )
    events: list[dict[str, object]] = []
    diagnostics: list[str] = []
    dispatches: list[dict[str, object]] = []
    actual_route: list[str] = []
    recovery_count = 0
    last_non_reviewer_final = ""
    failure = ""
    try:
        roles = load_roles(safe_workspace, role_config)
        schema = reviewer_schema_path()
        codex_home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
        session_root = safe_external_session_root(safe_workspace, codex_home / "sessions")
        codex_executable = trusted_codex_executable(safe_workspace)
    except RuntimeContractError as error:
        return _failed_before_dispatch(
            artifacts,
            base_route=base_route,
            workspace=safe_workspace,
            failure=str(error),
        )

    queue: list[tuple[str, str]] = [(role, task) for role in base_route]
    completed_context: list[str] = []
    role_counts: dict[str, int] = {}
    previous_completed: datetime | None = None
    reviewer_seen = False
    reviewer_approved = False
    for index, (role_name, role_task) in enumerate(queue):
        role = roles[role_name]
        role_counts[role_name] = role_counts.get(role_name, 0) + 1
        agent_id = f"{role_name}-{role_counts[role_name]:02d}"
        dispatch_name = f"dispatch-{index + 1:02d}-{role_name}"
        try:
            result = invoke_role(
                workspace=safe_workspace,
                artifact_root=artifacts.output_directory,
                session_root=session_root,
                codex_executable=codex_executable,
                dispatch_name=dispatch_name,
                role=role,
                task=role_task,
            upstream_context=bounded_context(completed_context),
                reviewer_schema=schema if role_name == "reviewer" else None,
            )
        except RuntimeContractError as error:
            failure = f"Role session setup failed for {dispatch_name}: {error}"
            diagnostics.append(f"[{dispatch_name}] {failure}")
            break
        actual_route.append(role_name)
        dispatches.append(dispatch_record(result, agent_id))
        if result.diagnostics.strip():
            diagnostics.append(f"[{dispatch_name}] {result.diagnostics.strip()}")
        if not result.valid:
            failure = f"Role session validation failed for {dispatch_name}: {result.failure}"
            diagnostics.append(f"[{dispatch_name}] {failure}")
            break
        if previous_completed is not None and result.started_value is not None and result.started_value < previous_completed:
            failure = f"{dispatch_name} timestamp validation failed: dispatch evidence is not sequential."
            diagnostics.append(f"[{dispatch_name}] {failure}")
            break
        previous_completed = result.completed_value
        events.extend(result.events)
        completed_context.append(f"Completed {role_name} result:\n{result.final_text}")
        if role_name != "reviewer":
            last_non_reviewer_final = result.final_text
            continue
        reviewer_seen = True
        review = review_output(result.final_text)
        if review is None:
            failure = f"Reviewer output violated the required schema for {dispatch_name}."
            diagnostics.append(f"[{dispatch_name}] {failure}")
            break
        verdict, review_summary, findings = review
        if verdict == "approved":
            reviewer_approved = True
            continue
        if recovery_count == 1:
            failure = f"Reviewer requested a second correction for {dispatch_name}."
            diagnostics.append(f"[{dispatch_name}] {failure}")
            break
        recovery_count = 1
        queue.extend(
            (
                ("worker", correction_task(task, review_summary, findings)),
                ("reviewer", task),
            )
        )
    success = not failure and (not reviewer_seen or reviewer_approved)
    if not success and not failure:
        failure = "Route did not reach a successful terminal state."
    summary = _summary(
        artifacts,
        success=success,
        base_route=base_route,
        actual_route=actual_route,
        recovery_count=recovery_count,
        failure=failure,
        workspace=safe_workspace,
    )
    return _persist(
        artifacts,
        events=events,
        diagnostics=diagnostics,
        dispatches=dispatches,
        aggregate_final=last_non_reviewer_final if success else "",
        summary=summary,
    )
