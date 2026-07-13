"""Public façade binding CLI routes to packaged orchestration engines."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import assert_never

from orchestration_config import (
    ConfigFileNotFoundError,
    ConfigReadError,
    ConfigValidationError,
    load_role_catalog,
)
from orchestration_contract_models import ResearchScope
from orchestration_controller import run_orchestration
from orchestration_controller_types import EXIT_INTERNAL, OrchestrationRequest
from orchestration_legacy import (
    LegacyRequest,
    load_powershell_role_catalog,
    load_python_legacy_role_catalog,
    run_powershell_legacy,
    run_python_legacy,
)
from orchestration_session import invoke_role_session
from orchestration_legacy_powershell import PowerShellLegacyResult
from orchestration_session_types import CodexExecutable
from orchestration_schema_validation import SCHEMA_DIRECTORY, SCHEMA_FILENAMES


class RuntimeRoute(StrEnum):
    RUNNER = "runner"
    WORKER_REVIEWER = "worker,reviewer"
    DEEP_WORKER_REVIEWER = "deep-reasoner,worker,reviewer"
    ORCHESTRATED = "orchestrated"


@dataclass(frozen=True, slots=True)
class RuntimeRequest:
    workspace: Path
    output_directory: Path
    route: RuntimeRoute
    task: str
    role_config: Path | None
    research_scope: ResearchScope
    compatibility_profile: str | None = None


@dataclass(frozen=True, slots=True)
class RuntimeResult:
    exit_code: int
    payload: str


def _summary(exit_code: int, failure: str, output: Path) -> str:
    return json.dumps(
        {
            "route_version": "orchestrated-v1",
            "success": False,
            "exit_code": exit_code,
            "output_directory": str(output),
            "final": str(output / "final.txt"),
            "manifest": str(output / "run-manifest.json"),
            "failure": failure,
            "dispatches": [],
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _normalize_powershell_result(
    result: PowerShellLegacyResult,
) -> PowerShellLegacyResult:
    """Restore diagnostics owned by the original PowerShell route boundary."""
    diagnostics = result.diagnostics.read_text(encoding="utf-8", errors="replace")
    appended: list[str] = []
    if "invalid Codex JSONL stdout" in diagnostics:
        appended.append("Invalid JSON role stdout was excluded from aggregate events.")
    if not result.failure.startswith("Role session validation failed"):
        if appended:
            with result.diagnostics.open("a", encoding="utf-8", newline="\n") as stream:
                stream.write("\n".join(appended) + "\n")
        return result
    records = [
        json.loads(line)
        for line in result.dispatches.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not records:
        return result
    current = records[-1]
    started_at = current["started_at"]
    completed_at = current["completed_at"]
    detail = ""
    try:
        started = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
        completed = datetime.fromisoformat(completed_at.replace("Z", "+00:00"))
    except ValueError:
        if "timestamp" in diagnostics.lower() or started_at or completed_at:
            detail = "Dispatch timestamps must be nonblank and parseable."
    else:
        if completed < started:
            detail = "Dispatch timestamp completion precedes its start."
        elif len(records) > 1:
            previous = datetime.fromisoformat(
                records[-2]["completed_at"].replace("Z", "+00:00")
            )
            if started < previous:
                detail = "Dispatch timestamp evidence is not sequential."
    if not detail:
        if appended:
            with result.diagnostics.open("a", encoding="utf-8", newline="\n") as stream:
                stream.write("\n".join(appended) + "\n")
        return result
    dispatch_name = f"dispatch-{len(records):02d}-{current['requested_role']}"
    failure = f"{dispatch_name} timestamp validation failed: {detail}"
    appended.append(failure)
    with result.diagnostics.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write("\n".join(appended) + "\n")
    normalized = replace(result, failure=failure)
    result.route_summary.write_text(
        json.dumps(normalized.to_summary(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return normalized


def execute(request: RuntimeRequest) -> RuntimeResult:
    """Execute one exact public route using its compatibility profile."""
    resolved_codex = shutil.which("codex") or "codex"
    executable = (
        CodexExecutable(
            os.environ.get("COMSPEC", "cmd.exe"),
            (),
            resolved_codex,
        )
        if os.name == "nt" and Path(resolved_codex).suffix.lower() in {".cmd", ".bat"}
        else CodexExecutable(resolved_codex, ())
    )
    match request.route:
        case RuntimeRoute.RUNNER | RuntimeRoute.WORKER_REVIEWER | RuntimeRoute.DEEP_WORKER_REVIEWER:
            if request.compatibility_profile == "powershell-legacy":
                catalog = load_powershell_role_catalog(request.workspace)
                reviewer_schema = (
                    request.workspace / "schemas" / "reviewer-output.schema.json"
                ).resolve(strict=True)
                result = _normalize_powershell_result(
                    run_powershell_legacy(
                        LegacyRequest(
                            request.workspace,
                            request.output_directory,
                            request.route.value,
                            request.task,
                            executable,
                        ),
                        catalog,
                        reviewer_schema,
                        invoke_role_session,
                    )
                )
                return RuntimeResult(
                    result.process_exit_code,
                    json.dumps(result.to_summary(), ensure_ascii=False, separators=(",", ":")),
                )
            catalog = load_python_legacy_role_catalog(request.workspace, request.role_config)
            result = run_python_legacy(
                LegacyRequest(
                    request.workspace,
                    request.output_directory,
                    request.route.value,
                    request.task,
                    executable,
                ),
                catalog,
            )
            return RuntimeResult(
                result.exit_code,
                json.dumps(result.to_payload(), ensure_ascii=False, separators=(",", ":")),
            )
        case RuntimeRoute.ORCHESTRATED:
            missing = tuple(
                SCHEMA_DIRECTORY / filename
                for filename in SCHEMA_FILENAMES.values()
                if not (SCHEMA_DIRECTORY / filename).is_file()
            )
            if missing:
                return RuntimeResult(2, _summary(2, "packaged schema is missing", request.output_directory))
            try:
                catalog = load_role_catalog(request.workspace, request.role_config)
            except (ConfigFileNotFoundError, ConfigReadError, ConfigValidationError) as error:
                return RuntimeResult(2, _summary(2, str(error), request.output_directory))
            result = run_orchestration(
                OrchestrationRequest(
                    request.workspace,
                    request.output_directory,
                    request.task,
                    request.research_scope,
                    catalog,
                    executable,
                )
            )
            failure = "internal controller failure" if result.exit_code == EXIT_INTERNAL else result.failure
            summary = {
                "route_version": "orchestrated-v1",
                "success": result.success,
                "exit_code": result.exit_code,
                "output_directory": str(result.output_directory),
                "final": str(result.final_path),
                "manifest": str(result.manifest_path),
                "failure": failure,
                "dispatches": [asdict(item) for item in result.dispatches],
            }
            return RuntimeResult(
                result.exit_code,
                json.dumps(summary, ensure_ascii=False, separators=(",", ":")),
            )
        case unreachable:
            assert_never(unreachable)


def internal_failure_payload() -> str:
    """Return the redacted terminal summary for a CLI-boundary defect."""
    return _summary(EXIT_INTERNAL, "internal controller failure", Path())
