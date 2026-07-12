from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Final


DEFAULT_CONFIG: Final = Path(__file__).parents[1] / "references" / "default-roles.toml"
ROUTES: Final[dict[str, tuple[str, ...]]] = {
    "runner": ("runner",),
    "worker,reviewer": ("worker", "reviewer"),
    "deep-reasoner,worker,reviewer": ("deep-reasoner", "worker", "reviewer"),
}


@dataclass(frozen=True, slots=True)
class Role:
    model: str
    reasoning_effort: str
    sandbox: str


def read_toml(path: Path) -> dict[str, object]:
    with path.open("rb") as file:
        return tomllib.load(file)


def load_roles(workspace: Path, explicit_config: Path | None) -> dict[str, Role]:
    source = read_toml(DEFAULT_CONFIG)
    configured = explicit_config or workspace / ".codex-orchestration.toml"
    override = read_toml(configured) if configured.is_file() else {}
    defaults = source["roles"]
    additions = override.get("roles", {})
    if not isinstance(defaults, dict) or not isinstance(additions, dict):
        raise ValueError("roles must be TOML tables")
    roles: dict[str, Role] = {}
    for name, values in defaults.items():
        if not isinstance(name, str) or not isinstance(values, dict):
            raise ValueError("invalid bundled role contract")
        candidate = dict(values)
        custom = additions.get(name)
        if custom is not None:
            if not isinstance(custom, dict):
                raise ValueError(f"roles.{name} must be a TOML table")
            candidate.update(custom)
        try:
            roles[name] = Role(
                model=str(candidate["model"]),
                reasoning_effort=str(candidate["reasoning_effort"]),
                sandbox=str(candidate["sandbox"]),
            )
        except KeyError as error:
            raise ValueError(f"roles.{name} is missing {error.args[0]}") from error
    if roles["worker"].sandbox != "workspace-write":
        raise ValueError("roles.worker.sandbox must be workspace-write")
    if any(roles[name].sandbox != "read-only" for name in roles if name != "worker"):
        raise ValueError("only roles.worker may use workspace-write")
    return roles


def run_role(workspace: Path, output: Path, role_name: str, role: Role, task: str) -> int:
    output.mkdir(parents=True, exist_ok=True)
    events = output / "events.jsonl"
    diagnostics = output / "diagnostics.log"
    final = output / "final.txt"
    command = (
        "codex",
        "exec",
        "--cd",
        str(workspace),
        "--strict-config",
        "--color",
        "never",
        "--json",
        "--model",
        role.model,
        "--sandbox",
        role.sandbox,
        "-c",
        f'model_reasoning_effort="{role.reasoning_effort}"',
        "--output-last-message",
        str(final),
        "-",
    )
    prompt = f"Act only as {role_name}.\n\nOriginal task:\n{task}\n"
    completed = subprocess.run(command, input=prompt, text=True, capture_output=True, check=False)
    events.write_text(completed.stdout, encoding="utf-8")
    diagnostics.write_text(completed.stderr, encoding="utf-8")
    return completed.returncode


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a bounded Codex orchestration route.")
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--route", choices=tuple(ROUTES), required=True)
    parser.add_argument("--task", required=True)
    parser.add_argument("--output-directory", type=Path, required=True)
    parser.add_argument("--role-config", type=Path)
    arguments = parser.parse_args()
    workspace = arguments.workspace.resolve()
    if not workspace.is_dir():
        parser.error("--workspace must be an existing directory")
    roles = load_roles(workspace, arguments.role_config)
    result: list[dict[str, object]] = []
    for index, name in enumerate(ROUTES[arguments.route], start=1):
        role = roles[name]
        dispatch = arguments.output_directory / f"dispatch-{index:02d}-{name}"
        code = run_role(workspace, dispatch, name, role, arguments.task)
        result.append({"role": name, "exit_code": code, "output": str(dispatch)})
        if code != 0:
            break
    print(json.dumps({"dispatches": result}, ensure_ascii=False))
    return 0 if all(entry["exit_code"] == 0 for entry in result) else 1


if __name__ == "__main__":
    raise SystemExit(main())
