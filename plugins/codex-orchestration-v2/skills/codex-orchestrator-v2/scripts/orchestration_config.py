"""Strict immutable role configuration for packaged orchestration."""

from __future__ import annotations

import tomllib
from collections.abc import Iterator, Mapping, MutableMapping
from dataclasses import dataclass
from datetime import date, datetime, time
from enum import StrEnum
from pathlib import Path
from typing import Final, assert_never


DEFAULT_CONFIG: Final = Path(__file__).parents[1] / "references" / "default-roles.toml"
OVERRIDE_FIELDS: Final = frozenset(("model", "reasoning_effort", "sandbox"))
DEFAULT_FIELDS: Final = OVERRIDE_FIELDS | frozenset(("developer_instructions",))

TomlScalar = str | int | float | bool | datetime | date | time
TomlValue = TomlScalar | list["TomlValue"] | dict[str, "TomlValue"]


class RoleName(StrEnum):
    """Canonical packaged orchestration roles."""

    DEEP_REASONER = "deep-reasoner"
    WORKER = "worker"
    RUNNER = "runner"
    REVIEWER = "reviewer"


class ConfigResolutionPolicy(StrEnum):
    """Supported override-source selection policies."""

    LAYERED = "layered"
    LEGACY_SINGLE_OVERRIDE = "legacy-single-override"


@dataclass(frozen=True, slots=True)
class RoleConfig:
    """One fully resolved role contract."""

    name: RoleName
    model: str
    reasoning_effort: str
    sandbox: str
    developer_instructions: str


@dataclass(frozen=True, slots=True)
class RoleCatalog:
    """Frozen snapshot of all four resolved roles."""

    deep_reasoner: RoleConfig
    worker: RoleConfig
    runner: RoleConfig
    reviewer: RoleConfig

    def get(self, name: RoleName) -> RoleConfig:
        """Return a role by its canonical name."""
        match name:
            case RoleName.DEEP_REASONER:
                return self.deep_reasoner
            case RoleName.WORKER:
                return self.worker
            case RoleName.RUNNER:
                return self.runner
            case RoleName.REVIEWER:
                return self.reviewer
            case unreachable:
                assert_never(unreachable)

    def __iter__(self) -> Iterator[RoleConfig]:
        return iter((self.deep_reasoner, self.worker, self.runner, self.reviewer))


@dataclass(frozen=True, slots=True)
class ConfigFileNotFoundError(Exception):
    """A required selected configuration path does not exist."""

    source: str
    path: Path

    def __str__(self) -> str:
        return f"{self.source} role config does not exist: {self.path}"


@dataclass(frozen=True, slots=True)
class ConfigReadError(Exception):
    """A configuration file cannot be decoded or parsed."""

    source: str
    path: Path
    reason: str

    def __str__(self) -> str:
        return f"cannot read {self.source} role config {self.path}: {self.reason}"


@dataclass(frozen=True, slots=True)
class ConfigValidationError(Exception):
    """A configuration value violates the role contract."""

    source: str
    location: str
    reason: str

    def __str__(self) -> str:
        return f"invalid {self.source} role config at {self.location}: {self.reason}"


def load_role_catalog(
    workspace: Path,
    explicit_config: Path | None = None,
    policy: ConfigResolutionPolicy = ConfigResolutionPolicy.LAYERED,
) -> RoleCatalog:
    """Resolve packaged, workspace, and explicit layers into one frozen snapshot."""
    roles = _parse_defaults(_read_toml(DEFAULT_CONFIG, "packaged"))
    workspace_config = workspace / ".codex-orchestration.toml"
    match policy:
        case ConfigResolutionPolicy.LAYERED:
            if workspace_config.exists():
                _apply_override(roles, _read_toml(workspace_config, "workspace"), "workspace")
            if explicit_config is not None:
                if not explicit_config.is_file():
                    raise ConfigFileNotFoundError(source="explicit", path=explicit_config)
                _apply_override(roles, _read_toml(explicit_config, "explicit"), "explicit")
        case ConfigResolutionPolicy.LEGACY_SINGLE_OVERRIDE:
            selected = explicit_config if explicit_config is not None else workspace_config
            source = "explicit" if explicit_config is not None else "workspace"
            if explicit_config is not None and not selected.is_file():
                raise ConfigFileNotFoundError(source=source, path=selected)
            if selected.is_file():
                _apply_override(roles, _read_toml(selected, source), source)
        case unreachable:
            assert_never(unreachable)
    _validate_permissions(roles)
    return RoleCatalog(
        deep_reasoner=roles[RoleName.DEEP_REASONER],
        worker=roles[RoleName.WORKER],
        runner=roles[RoleName.RUNNER],
        reviewer=roles[RoleName.REVIEWER],
    )


def _read_toml(path: Path, source: str) -> Mapping[str, TomlValue]:
    try:
        with path.open("rb") as stream:
            document: dict[str, TomlValue] = tomllib.load(stream)
    except FileNotFoundError:
        raise ConfigFileNotFoundError(source=source, path=path) from None
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise ConfigReadError(source=source, path=path, reason=str(error)) from error
    return document


def _roles_table(document: Mapping[str, TomlValue], source: str) -> Mapping[str, TomlValue]:
    unknown = set(document) - {"roles"}
    if unknown:
        key = sorted(unknown)[0]
        raise ConfigValidationError(source=source, location=key, reason="unknown top-level key")
    value = document.get("roles")
    if not isinstance(value, dict):
        raise ConfigValidationError(source=source, location="roles", reason="must be a TOML table")
    return value


def _parse_defaults(document: Mapping[str, TomlValue]) -> MutableMapping[RoleName, RoleConfig]:
    table = _roles_table(document, "packaged")
    expected_names = {role.value for role in RoleName}
    if set(table) != expected_names:
        raise ConfigValidationError(
            source="packaged", location="roles", reason="must define exactly the four canonical roles"
        )
    return {
        role: _parse_role(role, table[role.value], "packaged")
        for role in RoleName
    }


def _parse_role(role: RoleName, value: TomlValue, source: str) -> RoleConfig:
    location = f"roles.{role.value}"
    if not isinstance(value, dict):
        raise ConfigValidationError(source=source, location=location, reason="must be a TOML table")
    unknown = set(value) - DEFAULT_FIELDS
    if unknown:
        key = sorted(unknown)[0]
        raise ConfigValidationError(source=source, location=f"{location}.{key}", reason="unknown key")
    missing = DEFAULT_FIELDS - set(value)
    if missing:
        key = sorted(missing)[0]
        raise ConfigValidationError(source=source, location=f"{location}.{key}", reason="is required")
    strings: dict[str, str] = {}
    for key in DEFAULT_FIELDS:
        candidate = value[key]
        if type(candidate) is not str or not candidate.strip():
            raise ConfigValidationError(
                source=source, location=f"{location}.{key}", reason="must be a nonblank string"
            )
        strings[key] = candidate
    return RoleConfig(
        name=role,
        model=strings["model"],
        reasoning_effort=strings["reasoning_effort"],
        sandbox=strings["sandbox"],
        developer_instructions=strings.get("developer_instructions", ""),
    )


def _apply_override(
    roles: MutableMapping[RoleName, RoleConfig],
    document: Mapping[str, TomlValue],
    source: str,
) -> None:
    table = _roles_table(document, source)
    for raw_name, value in table.items():
        if raw_name not in {role.value for role in RoleName}:
            raise ConfigValidationError(
                source=source, location=f"roles.{raw_name}", reason="unknown role"
            )
        role_name = RoleName(raw_name)
        location = f"roles.{raw_name}"
        if not isinstance(value, dict):
            raise ConfigValidationError(source=source, location=location, reason="must be a TOML table")
        unknown = set(value) - OVERRIDE_FIELDS
        if unknown:
            key = sorted(unknown)[0]
            raise ConfigValidationError(source=source, location=f"{location}.{key}", reason="unknown key")
        current = roles[role_name]
        values = {
            "model": current.model,
            "reasoning_effort": current.reasoning_effort,
            "sandbox": current.sandbox,
        }
        for key, candidate in value.items():
            if type(candidate) is not str or not candidate.strip():
                raise ConfigValidationError(
                    source=source, location=f"{location}.{key}", reason="must be a nonblank string"
                )
            values[key] = candidate
        roles[role_name] = RoleConfig(
            name=role_name,
            model=values["model"],
            reasoning_effort=values["reasoning_effort"],
            sandbox=values["sandbox"],
            developer_instructions=current.developer_instructions,
        )


def _validate_permissions(roles: Mapping[RoleName, RoleConfig]) -> None:
    for role in RoleName:
        required = "workspace-write" if role is RoleName.WORKER else "read-only"
        if roles[role].sandbox != required:
            raise ConfigValidationError(
                source="resolved",
                location=f"roles.{role.value}.sandbox",
                reason=f"must be {required}",
            )
