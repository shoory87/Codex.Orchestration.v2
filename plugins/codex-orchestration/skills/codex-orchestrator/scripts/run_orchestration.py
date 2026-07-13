"""Thin standard-library CLI for the installable orchestration runtime."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final


MINIMUM_PYTHON: Final = (3, 11)
ORCHESTRATED_ROUTE_VERSION: Final = "orchestrated-v1"
ROUTES: Final = (
    "runner",
    "worker,reviewer",
    "deep-reasoner,worker,reviewer",
    "orchestrated",
)


@dataclass(frozen=True, slots=True)
class CliError(Exception):
    reason: str

    def __str__(self) -> str:
        return self.reason


@dataclass(frozen=True, slots=True)
class CliInputs:
    workspace: Path
    output_directory: Path
    route: str
    task: str
    role_config: Path | None
    research_scope: str
    compatibility_profile: str | None


@dataclass(frozen=True, slots=True)
class TerminalFailure:
    route_version: str
    success: bool
    exit_code: int
    output_directory: str
    final: str
    manifest: str
    failure: str
    dispatches: tuple[()]


def _terminal_failure(exit_code: int, output: Path, failure: str) -> str:
    summary = TerminalFailure(
        ORCHESTRATED_ROUTE_VERSION,
        False,
        exit_code,
        str(output),
        str(output / "final.txt"),
        str(output / "run-manifest.json"),
        failure,
        (),
    )
    return json.dumps(asdict(summary), ensure_ascii=False, separators=(",", ":"))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run a bounded Codex orchestration route.")
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--route", required=True, metavar="{" + ",".join(ROUTES) + "}")
    tasks = parser.add_mutually_exclusive_group(required=True)
    tasks.add_argument("--task")
    tasks.add_argument("--task-file", type=Path)
    parser.add_argument("--output-directory", type=Path, required=True)
    parser.add_argument("--role-config", type=Path)
    parser.add_argument("--research-scope", choices=("local", "web"), default="local")
    parser.add_argument(
        "--compatibility-profile",
        choices=("powershell-legacy",),
        help=argparse.SUPPRESS,
    )
    return parser


def _read_task(inline: str | None, task_file: Path | None) -> str:
    if task_file is None:
        task = inline or ""
    else:
        try:
            content = task_file.read_bytes()
        except OSError as error:
            raise CliError(f"cannot read --task-file: {error}") from error
        if content.startswith(b"\xef\xbb\xbf"):
            raise CliError("--task-file must be UTF-8 without a BOM")
        try:
            task = content.decode("utf-8", errors="strict")
        except UnicodeDecodeError as error:
            raise CliError("--task-file must contain strict UTF-8") from error
    if not task.strip():
        raise CliError("task must be nonblank")
    return task


def _inputs(namespace: argparse.Namespace) -> CliInputs:
    try:
        workspace = namespace.workspace.resolve(strict=True)
    except OSError as error:
        raise CliError("--workspace must be an existing directory") from error
    if not workspace.is_dir():
        raise CliError("--workspace must be an existing directory")
    route = namespace.route
    if namespace.compatibility_profile == "powershell-legacy":
        route = ",".join(component.strip() for component in route.split(","))
    if route not in ROUTES:
        raise CliError(f"unsupported route: {route!r}")
    return CliInputs(
        workspace,
        namespace.output_directory,
        route,
        _read_task(namespace.task, namespace.task_file),
        namespace.role_config,
        namespace.research_scope,
        namespace.compatibility_profile,
    )


def main() -> int:  # noqa: BROAD_EXCEPT_OK - sole CLI boundary redacts unexpected defects.
    parser = _parser()
    if sys.version_info < MINIMUM_PYTHON:
        parser.error("Python 3.11 or newer is required")
    arguments = parser.parse_args()
    requested_output = arguments.output_directory
    try:
        requested_output = requested_output.resolve()
        inputs = _inputs(arguments)
        from orchestration_contract_models import ResearchScope
        from orchestration_engine import RuntimeRequest, RuntimeRoute, execute

        result = execute(
            RuntimeRequest(
                inputs.workspace,
                inputs.output_directory,
                RuntimeRoute(inputs.route),
                inputs.task,
                inputs.role_config,
                ResearchScope(inputs.research_scope),
                inputs.compatibility_profile,
            )
        )
    except CliError as error:
        parser.error(str(error))
    except KeyboardInterrupt:
        if arguments.route == "orchestrated":
            print(_terminal_failure(130, requested_output, "user cancellation"))
        return 130
    except Exception:  # noqa: BROAD_EXCEPT_OK - terminal boundary must not disclose internals.
        if arguments.route == "orchestrated":
            print(_terminal_failure(70, requested_output, "internal controller failure"))
        return 70
    print(result.payload)
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
