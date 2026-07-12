"""Workspace-native role contract snapshots for PowerShell compatibility."""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from orchestration_config import RoleCatalog, RoleConfig, RoleName, TomlValue


@dataclass(frozen=True, slots=True)
class PowerShellContractError(Exception):
    role: RoleName
    path: Path
    reason: str

    def __str__(self) -> str:
        return f"invalid PowerShell legacy contract for {self.role.value} at {self.path}: {self.reason}"


def _required_string(document: Mapping[str, TomlValue], key: str, role: RoleName, path: Path) -> str:
    value = document.get(key)
    if type(value) is not str or not value.strip():
        raise PowerShellContractError(role=role, path=path, reason=f"{key} must be a nonblank string")
    return value


def _load_role(workspace: Path, role: RoleName) -> RoleConfig:
    path = workspace / ".codex" / "agents" / f"{role.value}.toml"
    try:
        with path.open("rb") as stream:
            document: dict[str, TomlValue] = tomllib.load(stream)
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise PowerShellContractError(role=role, path=path, reason=str(error)) from error
    return RoleConfig(
        name=role,
        model=_required_string(document, "model", role, path),
        reasoning_effort=_required_string(document, "model_reasoning_effort", role, path),
        sandbox=_required_string(document, "sandbox_mode", role, path),
        developer_instructions=_required_string(
            document, "developer_instructions", role, path
        ).strip(),
    )


def load_powershell_role_catalog(workspace: Path) -> RoleCatalog:
    """Load all four native contracts into one immutable pre-dispatch snapshot."""
    roles = {role: _load_role(workspace, role) for role in RoleName}
    return RoleCatalog(
        deep_reasoner=roles[RoleName.DEEP_REASONER],
        worker=roles[RoleName.WORKER],
        runner=roles[RoleName.RUNNER],
        reviewer=roles[RoleName.REVIEWER],
    )
