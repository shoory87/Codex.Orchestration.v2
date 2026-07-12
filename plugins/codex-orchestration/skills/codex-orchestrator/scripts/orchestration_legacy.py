"""Compatibility engines for the two pre-v0.2 orchestration profiles."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol, TypedDict

from orchestration_config import ConfigResolutionPolicy, RoleCatalog, RoleName, load_role_catalog
from orchestration_session_types import (
    CodexExecutable,
    OutputDirectory,
    SessionRequest,
    SessionResult,
    StageContext,
    StageName,
    TaskText,
    TimestampText,
    WorkspacePath,
)


class LegacyProfile(StrEnum):
    """Stable names of the intentionally distinct legacy profiles."""

    PYTHON = "python-legacy"
    POWERSHELL = "powershell-legacy"


class LegacyDispatchPayload(TypedDict):
    role: str
    exit_code: int
    output: str


class PythonLegacyPayload(TypedDict):
    dispatches: list[LegacyDispatchPayload]


class SessionInvoker(Protocol):
    def __call__(self, request: SessionRequest) -> SessionResult: ...


@dataclass(frozen=True, slots=True)
class LegacyRouteError(Exception):
    route: str

    def __str__(self) -> str:
        return f"unsupported legacy route: {self.route!r}"


@dataclass(frozen=True, slots=True)
class LegacyRequest:
    workspace: Path
    output_directory: Path
    route: str
    task: str
    codex_executable: CodexExecutable
    timeout_seconds: float | None = None


@dataclass(frozen=True, slots=True)
class LegacyDispatch:
    role: str
    exit_code: int
    output: Path

    def to_payload(self) -> LegacyDispatchPayload:
        return {"role": self.role, "exit_code": self.exit_code, "output": str(self.output)}


@dataclass(frozen=True, slots=True)
class PythonLegacyResult:
    dispatches: tuple[LegacyDispatch, ...]
    exit_code: int

    def to_payload(self) -> PythonLegacyPayload:
        return {"dispatches": [dispatch.to_payload() for dispatch in self.dispatches]}


LEGACY_ROUTES: Final = {
    "runner": (RoleName.RUNNER,),
    "worker,reviewer": (RoleName.WORKER, RoleName.REVIEWER),
    "deep-reasoner,worker,reviewer": (
        RoleName.DEEP_REASONER,
        RoleName.WORKER,
        RoleName.REVIEWER,
    ),
}


def parse_legacy_route(route: str) -> tuple[RoleName, ...]:
    """Parse only the three exact, case-sensitive legacy route spellings."""
    try:
        return LEGACY_ROUTES[route]
    except KeyError:
        raise LegacyRouteError(route=route) from None


def parse_powershell_legacy_route(route: str) -> tuple[RoleName, ...]:
    """Apply PowerShell's split-and-trim behavior before exact route matching."""
    normalized = ",".join(component.strip() for component in route.split(","))
    return parse_legacy_route(normalized)


def load_python_legacy_role_catalog(
    workspace: Path,
    explicit_config: Path | None = None,
) -> RoleCatalog:
    """Resolve defaults plus exactly one optional legacy override source."""
    return load_role_catalog(
        workspace,
        explicit_config,
        ConfigResolutionPolicy.LEGACY_SINGLE_OVERRIDE,
    )


def run_python_legacy(
    request: LegacyRequest,
    catalog: RoleCatalog,
    invoke: SessionInvoker | None = None,
) -> PythonLegacyResult:
    """Run the Python legacy stop-on-child-failure dispatch profile."""
    if invoke is None:
        from orchestration_legacy_python import invoke_python_legacy

        invoke = invoke_python_legacy
    dispatches: list[LegacyDispatch] = []
    previous_completed_at: TimestampText | None = None
    for index, role_name in enumerate(parse_legacy_route(request.route), start=1):
        output = request.output_directory / f"dispatch-{index:02d}-{role_name.value}"
        result = invoke(
            SessionRequest(
                workspace=WorkspacePath(request.workspace),
                output_directory=OutputDirectory(output),
                role=catalog.get(role_name),
                stage=StageName(role_name.value),
                task=TaskText(request.task),
                context=StageContext(""),
                codex_executable=request.codex_executable,
                previous_completed_at=previous_completed_at,
                timeout_seconds=request.timeout_seconds,
            )
        )
        dispatches.append(
            LegacyDispatch(role=role_name.value, exit_code=result.exit_code, output=output)
        )
        if not result.valid:
            return PythonLegacyResult(dispatches=tuple(dispatches), exit_code=1)
        previous_completed_at = TimestampText(result.evidence.completed_at)
    return PythonLegacyResult(dispatches=tuple(dispatches), exit_code=0)


from orchestration_legacy_contracts import load_powershell_role_catalog

if TYPE_CHECKING:
    from orchestration_legacy_powershell import PowerShellLegacyResult


def run_powershell_legacy(
    request: LegacyRequest,
    catalog: RoleCatalog,
    reviewer_schema: Path,
    invoke: SessionInvoker,
) -> PowerShellLegacyResult:
    """Run the PowerShell compatibility engine without a module import cycle."""
    from orchestration_legacy_powershell import run_powershell_legacy as run_engine

    return run_engine(request, catalog, reviewer_schema, invoke)


__all__ = (
    "LegacyProfile",
    "LegacyRequest",
    "PythonLegacyResult",
    "parse_legacy_route",
    "parse_powershell_legacy_route",
    "load_powershell_role_catalog",
    "load_python_legacy_role_catalog",
    "run_powershell_legacy",
    "run_python_legacy",
)
