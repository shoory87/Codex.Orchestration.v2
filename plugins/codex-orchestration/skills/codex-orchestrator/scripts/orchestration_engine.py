"""Public façade binding CLI routes to packaged orchestration engines."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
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
    load_python_legacy_role_catalog,
    run_python_legacy,
)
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


def execute(request: RuntimeRequest) -> RuntimeResult:
    """Execute one exact public route using its compatibility profile."""
    executable = CodexExecutable("codex", ())
    match request.route:
        case RuntimeRoute.RUNNER | RuntimeRoute.WORKER_REVIEWER | RuntimeRoute.DEEP_WORKER_REVIEWER:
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
