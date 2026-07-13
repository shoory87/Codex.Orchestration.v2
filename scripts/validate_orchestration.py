from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any


PROJECT_EXPECTED: dict[tuple[str, ...], Any] = {
    ("model",): "gpt-5.6-sol",
    ("model_reasoning_effort",): "high",
    ("sandbox_mode",): "read-only",
    ("agents", "max_threads"): 4,
    ("agents", "max_depth"): 1,
}

AGENT_EXPECTED: dict[str, dict[str, str]] = {
    "deep-reasoner": {
        "model": "gpt-5.6-sol",
        "model_reasoning_effort": "xhigh",
        "sandbox_mode": "read-only",
    },
    "worker": {
        "model": "gpt-5.6-terra",
        "model_reasoning_effort": "medium",
        "sandbox_mode": "workspace-write",
    },
    "runner": {
        "model": "gpt-5.6-luna",
        "model_reasoning_effort": "low",
        "sandbox_mode": "read-only",
    },
    "reviewer": {
        "model": "gpt-5.6-terra",
        "model_reasoning_effort": "high",
        "sandbox_mode": "read-only",
    },
}

SKILL_MARKERS = (
    "name: codex-orchestrator",
    "deep-reasoner",
    "worker",
    "runner",
    "reviewer",
    "overlapping workers",
    "status, files, validation, risks, and next action",
)

PROFILE_ROLE_NAMES = ("deep-reasoner", "worker", "runner", "reviewer")
PROFILE_TUPLE_FIELDS = ("role", "model", "reasoning_effort")
PROFILE_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _load_toml(path: Path) -> tuple[dict[str, Any], list[str]]:
    if not path.is_file():
        return {}, [f"missing file: {path.as_posix()}"]
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle), []
    except tomllib.TOMLDecodeError as exc:
        return {}, [f"invalid TOML in {path.as_posix()}: {exc}"]


def _read_nested(data: dict[str, Any], keys: tuple[str, ...]) -> Any:
    current: Any = data
    for key in keys:
        if not isinstance(current, dict) or key not in current:
            return None
        current = current[key]
    return current


def _resolve_pilot_role_profile(root: Path, profile_name: str) -> tuple[dict[str, Any] | None, list[str]]:
    """Resolve only an allowlisted profile through the canonical PowerShell resolver."""
    environment = os.environ.copy()
    environment["PILOT_STATIC_PROFILE_ROOT"] = str(root)
    environment["PILOT_STATIC_PROFILE_NAME"] = profile_name
    script = (
        "$ErrorActionPreference = 'Stop'; "
        ". (Join-Path $env:PILOT_STATIC_PROFILE_ROOT 'scripts\\PilotEvaluation.SafeIO.ps1'); "
        ". (Join-Path $env:PILOT_STATIC_PROFILE_ROOT 'scripts\\PilotEvaluation.Profiles.ps1'); "
        "Resolve-PilotRoleProfile -Root $env:PILOT_STATIC_PROFILE_ROOT "
        "-RoleProfile $env:PILOT_STATIC_PROFILE_NAME | ConvertTo-Json -Depth 5 -Compress"
    )
    try:
        result = subprocess.run(
            ("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script),
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None, ["pilot role profile could not be resolved by the canonical resolver"]
    if result.returncode != 0:
        return None, ["pilot role profile is not an allowlisted canonical profile"]
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None, ["canonical pilot role profile resolver returned invalid JSON"]
    if not isinstance(payload, dict):
        return None, ["canonical pilot role profile resolver returned a non-object"]
    return payload, []


def validate_role_profile(root: Path, profile_name: str) -> list[str]:
    """Check the selected named profile and its complete resolved tuple map."""
    profile, errors = _resolve_pilot_role_profile(root, profile_name)
    if profile is None:
        return errors
    if set(profile) != {"name", "sha256", "tuples"}:
        return [*errors, "canonical pilot role profile fields are invalid"]
    if profile["name"] != profile_name or not isinstance(profile["name"], str):
        errors.append("canonical pilot role profile name is invalid")
    if not isinstance(profile["sha256"], str) or PROFILE_SHA256_RE.fullmatch(profile["sha256"]) is None:
        errors.append("canonical pilot role profile hash is invalid")
    tuples = profile["tuples"]
    if not isinstance(tuples, list) or len(tuples) != len(PROFILE_ROLE_NAMES):
        return [*errors, "canonical pilot role profile tuples are incomplete"]
    observed_roles: list[str] = []
    for tuple_value in tuples:
        if not isinstance(tuple_value, dict) or set(tuple_value) != set(PROFILE_TUPLE_FIELDS):
            errors.append("canonical pilot role profile tuple fields are invalid")
            continue
        role = tuple_value["role"]
        model = tuple_value["model"]
        reasoning_effort = tuple_value["reasoning_effort"]
        if not all(isinstance(value, str) and value.strip() for value in (role, model, reasoning_effort)):
            errors.append("canonical pilot role profile tuple values are invalid")
            continue
        observed_roles.append(role)
    if tuple(observed_roles) != PROFILE_ROLE_NAMES:
        errors.append("canonical pilot role profile tuple roles are invalid")
    return errors


def validate_agents(root: Path, role_profile: str | None = None) -> list[str]:
    errors: list[str] = []
    config, config_errors = _load_toml(root / ".codex" / "config.toml")
    errors.extend(config_errors)
    for keys, expected in PROJECT_EXPECTED.items():
        actual = _read_nested(config, keys)
        if actual != expected:
            errors.append(f"config {'.'.join(keys)} must be {expected!r}, got {actual!r}")

    for name, expected_fields in AGENT_EXPECTED.items():
        agent, agent_errors = _load_toml(root / ".codex" / "agents" / f"{name}.toml")
        errors.extend(agent_errors)
        if agent.get("name") != name:
            errors.append(f"{name} name must be {name!r}")
        for field, expected in expected_fields.items():
            actual = agent.get(field)
            if actual != expected:
                if name == "worker" and field == "sandbox_mode":
                    errors.append(f"{name} {field} must be {expected}")
                else:
                    errors.append(f"{name} {field} must be {expected}, got {actual!r}")
        if not isinstance(agent.get("description"), str) or not agent.get("description", "").strip():
            errors.append(f"{name} description must be non-empty")
        if not isinstance(agent.get("developer_instructions"), str) or not agent.get("developer_instructions", "").strip():
            errors.append(f"{name} developer_instructions must be non-empty")

    if (root / ".codex" / "hooks.json").exists():
        errors.append(".codex/hooks.json is excluded from the first pilot")
    if (root / "AGENTS.md").exists() or (root / "AGENTS.override.md").exists():
        errors.append("AGENTS.md files are excluded from the first pilot")
    if role_profile is not None:
        errors.extend(validate_role_profile(root, role_profile))
    return errors


def validate_skill(root: Path) -> list[str]:
    path = root / ".agents" / "skills" / "codex-orchestrator" / "SKILL.md"
    if not path.is_file():
        return [f"missing file: {path.as_posix()}"]
    text = path.read_text(encoding="utf-8")
    errors: list[str] = []
    for marker in SKILL_MARKERS:
        if marker not in text:
            label = marker.split(":", 1)[-1].strip() if marker.startswith("name:") else marker
            errors.append(f"skill must mention {label}")
    return errors


def validate(root: Path, scope: str, role_profile: str | None = None) -> list[str]:
    errors: list[str] = []
    if scope in {"agents", "all"}:
        errors.extend(validate_agents(root, role_profile))
    if scope in {"skill", "all"}:
        errors.extend(validate_skill(root))
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate the Codex orchestration pilot contract.")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--scope", choices=("agents", "skill", "all"), default="all")
    parser.add_argument("--role-profile", default="default")
    args = parser.parse_args()
    errors = validate(args.root.resolve(), args.scope, args.role_profile)
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    print(f"OK: orchestration {args.scope} contract is valid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
