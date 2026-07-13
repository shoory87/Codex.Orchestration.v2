from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from _runtime_paths import RuntimeContractError, entry_exists, safe_regular_file


ROLE_SANDBOX_POLICY: Final[dict[str, str]] = {
    "deep-reasoner": "read-only",
    "worker": "workspace-write",
    "runner": "read-only",
    "reviewer": "read-only",
}
ROLE_ORDER: Final[tuple[str, ...]] = tuple(ROLE_SANDBOX_POLICY)
DEFAULT_CONFIG: Final = Path(__file__).absolute().parents[1] / "references" / "default-roles.toml"
REVIEWER_SCHEMA: Final = Path(__file__).absolute().parents[1] / "references" / "reviewer-output.schema.json"


@dataclass(frozen=True, slots=True)
class Role:
    """A snapshotted role contract accepted by the package controller."""

    name: str
    model: str
    reasoning_effort: str
    sandbox: str
    developer_instructions: str


def _read_toml(path: Path, label: str) -> dict[str, object]:
    safe_path = safe_regular_file(path, label)
    try:
        with safe_path.open("rb") as file:
            raw = tomllib.load(file)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise RuntimeContractError(f"{label} is malformed TOML: {safe_path}") from error
    if type(raw) is not dict:
        raise RuntimeContractError(f"{label} must be a TOML table: {safe_path}")
    return raw


def _table(value: object, label: str) -> dict[str, object]:
    if type(value) is not dict:
        raise RuntimeContractError(f"{label} must be a TOML table.")
    return value


def _nonblank_text(table: dict[str, object], key: str, label: str) -> str:
    value = table.get(key)
    if not isinstance(value, str) or not value.strip():
        raise RuntimeContractError(f"{label}.{key} must be a nonblank string.")
    return value


def _default_roles() -> dict[str, Role]:
    raw = _read_toml(DEFAULT_CONFIG, "Bundled role contract")
    if set(raw) != {"roles"}:
        raise RuntimeContractError("Bundled role contract has unsupported top-level keys.")
    values = _table(raw["roles"], "Bundled roles")
    if set(values) != set(ROLE_ORDER):
        raise RuntimeContractError("Bundled role contract must define exactly the known roles.")
    roles: dict[str, Role] = {}
    required = {"model", "reasoning_effort", "sandbox", "developer_instructions"}
    for name in ROLE_ORDER:
        candidate = _table(values[name], f"Bundled roles.{name}")
        if set(candidate) != required:
            raise RuntimeContractError(f"Bundled roles.{name} has unsupported or missing fields.")
        sandbox = _nonblank_text(candidate, "sandbox", f"Bundled roles.{name}")
        if sandbox != ROLE_SANDBOX_POLICY[name]:
            raise RuntimeContractError(f"Bundled roles.{name}.sandbox violates fixed package policy.")
        roles[name] = Role(
            name=name,
            model=_nonblank_text(candidate, "model", f"Bundled roles.{name}"),
            reasoning_effort=_nonblank_text(candidate, "reasoning_effort", f"Bundled roles.{name}"),
            sandbox=sandbox,
            developer_instructions=_nonblank_text(
                candidate, "developer_instructions", f"Bundled roles.{name}"
            ),
        )
    return roles


def _override_path(workspace: Path, explicit_config: Path | None) -> Path | None:
    if explicit_config is not None:
        if not entry_exists(explicit_config):
            raise RuntimeContractError(f"Explicit --role-config file is missing: {explicit_config}")
        return safe_regular_file(explicit_config, "Explicit --role-config")
    implicit = workspace / ".codex-orchestration.toml"
    if not entry_exists(implicit):
        return None
    return safe_regular_file(implicit, "Workspace role-config")


def _apply_overrides(roles: dict[str, Role], override: dict[str, object]) -> dict[str, Role]:
    if not override:
        return roles
    if set(override) != {"roles"}:
        raise RuntimeContractError("Role-config has unsupported top-level keys.")
    values = _table(override["roles"], "Role-config roles")
    updated = dict(roles)
    for name, raw_values in values.items():
        if name not in ROLE_SANDBOX_POLICY:
            raise RuntimeContractError(f"Role-config contains unknown role: {name}")
        candidate = _table(raw_values, f"Role-config roles.{name}")
        if not candidate:
            raise RuntimeContractError(f"Role-config roles.{name} must not be empty.")
        if "sandbox" in candidate:
            raise RuntimeContractError("Role-config sandbox overrides are not allowed.")
        if set(candidate) - {"model", "reasoning_effort"}:
            raise RuntimeContractError(f"Role-config roles.{name} has unsupported fields.")
        model = updated[name].model
        effort = updated[name].reasoning_effort
        if "model" in candidate:
            model = _nonblank_text(candidate, "model", f"Role-config roles.{name}")
        if "reasoning_effort" in candidate:
            effort = _nonblank_text(candidate, "reasoning_effort", f"Role-config roles.{name}")
        updated[name] = Role(
            name=name,
            model=model,
            reasoning_effort=effort,
            sandbox=ROLE_SANDBOX_POLICY[name],
            developer_instructions=updated[name].developer_instructions,
        )
    return updated


def load_roles(workspace: Path, explicit_config: Path | None) -> dict[str, Role]:
    """Load fixed policy roles with model/effort-only optional customization."""
    overrides_path = _override_path(workspace, explicit_config)
    overrides = {} if overrides_path is None else _read_toml(overrides_path, "Role-config")
    return _apply_overrides(_default_roles(), overrides)


def reviewer_schema_path() -> Path:
    """Return the safe bundled reviewer schema path used in every reviewer dispatch."""
    return safe_regular_file(REVIEWER_SCHEMA, "Bundled reviewer schema")
