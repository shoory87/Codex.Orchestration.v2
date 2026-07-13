from __future__ import annotations

import argparse
import sys
import tomllib
from pathlib import Path
from typing import Any

if __package__:
    from scripts.orchestration_package_validation import validate_package
else:
    from orchestration_package_validation import validate_package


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
    "name: codex-orchestrator-v2",
    "deep-reasoner",
    "worker",
    "runner",
    "reviewer",
    "overlapping workers",
    "status, files, validation, risks, and next action",
)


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


def validate_agents(root: Path) -> list[str]:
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
    return errors


def validate_skill(root: Path) -> list[str]:
    path = root / ".agents" / "skills" / "codex-orchestrator-v2" / "SKILL.md"
    if not path.is_file():
        return [f"missing file: {path.as_posix()}"]
    text = path.read_text(encoding="utf-8")
    errors: list[str] = []
    for marker in SKILL_MARKERS:
        if marker not in text:
            label = marker.split(":", 1)[-1].strip() if marker.startswith("name:") else marker
            errors.append(f"skill must mention {label}")
    return errors


def validate(root: Path, scope: str) -> list[str]:
    errors: list[str] = []
    if scope in {"agents", "all"}:
        errors.extend(validate_agents(root))
    if scope in {"skill", "all"}:
        errors.extend(validate_skill(root))
    if scope in {"package", "all"}:
        errors.extend(validate_package(root))
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate the Codex orchestration pilot contract.")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--scope", choices=("agents", "skill", "package", "all"), default="all")
    args = parser.parse_args()
    errors = validate(args.root.resolve(), args.scope)
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    print(f"OK: orchestration {args.scope} contract is valid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
