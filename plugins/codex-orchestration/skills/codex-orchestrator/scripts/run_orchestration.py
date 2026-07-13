from __future__ import annotations

import argparse
import json
from pathlib import Path

from _runtime_paths import RuntimeContractError
from _runtime_route import run_route


def main() -> int:
    """Parse the stable command-line API and print one JSON result when possible."""
    parser = argparse.ArgumentParser(description="Run a bounded Codex orchestration route.")
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--route", required=True)
    parser.add_argument("--task", required=True)
    parser.add_argument("--output-directory", type=Path, required=True)
    parser.add_argument("--role-config", type=Path)
    arguments = parser.parse_args()
    try:
        result = run_route(
            arguments.workspace,
            arguments.route,
            arguments.task,
            arguments.output_directory,
            arguments.role_config,
        )
    except RuntimeContractError as error:
        print(
            json.dumps(
                {"success": False, "failure": str(error), "artifacts_written": False},
                ensure_ascii=False,
            )
        )
        return 1
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return 0 if result["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
