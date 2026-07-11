# /// script
# requires-python = ">=3.11"
# ///
# --- How to run ---
# python scripts/pilot_static_validation.py <case> <case-directory>

from __future__ import annotations

import ast
import hashlib
import json
import os
import stat
import sys
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final

from pilot_static_cases import VALIDATORS
from pilot_static_risk_cases import RISK_VALIDATORS
from pilot_static_transfer_case import TRANSFER_VALIDATORS


MAX_SOURCE_BYTES: Final = 65_536
EXPECTED_FILES: Final = {
    3: ("greeting.py", "test_greeting.py"),
    4: ("calculator.py", "test_calculator.py"),
    5: ("inventory/models.py", "inventory/service.py", "test_inventory.py"),
    6: ("orders.py", "test_orders.py"),
    7: ("cache.py", "test_cache.py"),
    8: ("transfer.py", "test_transfer.py"),
}
BLOCKED_IMPORTS: Final = {"os", "pathlib", "shutil", "socket", "subprocess"}
BLOCKED_CALLS: Final = {
    "__import__",
    "compile",
    "create_connection",
    "eval",
    "exec",
    "open",
    "popen",
    "rmtree",
    "run",
    "system",
    "unlink",
    "urlopen",
    "write_bytes",
    "write_text",
}


@dataclass(frozen=True, slots=True)
class SourceIdentity:
    relative: str
    resolved: str
    size: int
    sha256: str


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _has_reparse_component(case_path: Path, relative: str) -> bool:
    current = case_path
    for part in ("", *Path(relative).parts):
        if part:
            current /= part
        info = os.lstat(current)
        attributes = getattr(info, "st_file_attributes", 0)
        reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        if stat.S_ISLNK(info.st_mode) or attributes & reparse_flag:
            return True
    return False


def _read_tree(case_path: Path, relative: str) -> tuple[ast.Module, SourceIdentity] | None:
    path = case_path / Path(relative)
    try:
        resolved_root = case_path.resolve(strict=True)
        resolved_path = path.resolve(strict=True)
        if (
            _has_reparse_component(case_path, relative)
            or resolved_root not in resolved_path.parents
            or path.stat().st_size > MAX_SOURCE_BYTES
        ):
            return None
        with path.open("rb") as handle:
            data = handle.read(MAX_SOURCE_BYTES + 1)
        if len(data) > MAX_SOURCE_BYTES:
            return None
        tree = ast.parse(data.decode("utf-8", errors="strict"), filename=relative)
        if (
            _has_reparse_component(case_path, relative)
            or path.resolve(strict=True) != resolved_path
        ):
            return None
    except (OSError, RuntimeError, SyntaxError, UnicodeDecodeError):
        return None
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            modules = (
                tuple(alias.name.split(".", 1)[0] for alias in node.names)
                if isinstance(node, ast.Import)
                else ((node.module or "").split(".", 1)[0],)
            )
            if BLOCKED_IMPORTS.intersection(modules):
                return None
        if isinstance(node, (ast.While, ast.AsyncFunctionDef, ast.Await, ast.Yield, ast.YieldFrom)):
            return None
        if isinstance(node, ast.Call) and _call_name(node.func) in BLOCKED_CALLS:
            return None
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue
        return None
    return tree, SourceIdentity(
        relative=relative.replace("\\", "/"),
        resolved=str(resolved_path),
        size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
    )


def validate(case: int, case_path: Path) -> tuple[SourceIdentity, ...] | None:
    expected = EXPECTED_FILES.get(case)
    if expected is None or not case_path.is_dir():
        return None
    results = tuple(_read_tree(case_path, relative) for relative in expected)
    if any(result is None for result in results):
        return None
    parsed = tuple(result for result in results if result is not None)
    trees = tuple(tree for tree, _ in parsed)
    validator = VALIDATORS.get(case) or RISK_VALIDATORS.get(case) or TRANSFER_VALIDATORS.get(case)
    if len(parsed) != len(expected) or validator is None or not validator(trees):
        return None
    return tuple(identity for _, identity in parsed)


def main(arguments: Iterable[str]) -> int:
    values = tuple(arguments)
    if len(values) != 2 or not values[0].isdigit():
        return 2
    identities = validate(int(values[0]), Path(values[1]))
    if identities is None:
        return 1
    print(json.dumps({"files": [asdict(identity) for identity in identities]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
