# /// script
# requires-python = ">=3.11"
# ///
# --- How to run ---
# python scripts/pilot_static_validation.py <case> <case-directory>

from __future__ import annotations

import ast
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Final

from pilot_static_cases import VALIDATORS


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


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _read_tree(case_path: Path, relative: str) -> ast.Module | None:
    path = case_path / Path(relative)
    try:
        resolved_root = case_path.resolve(strict=True)
        resolved_path = path.resolve(strict=True)
        if (
            path.is_symlink()
            or resolved_root not in resolved_path.parents
            or path.stat().st_size > MAX_SOURCE_BYTES
        ):
            return None
        data = path.read_bytes()
        if len(data) > MAX_SOURCE_BYTES:
            return None
        tree = ast.parse(data.decode("utf-8", errors="strict"), filename=relative)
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
    return tree


def validate(case: int, case_path: Path) -> bool:
    expected = EXPECTED_FILES.get(case)
    if expected is None or not case_path.is_dir():
        return False
    trees = tuple(_read_tree(case_path, relative) for relative in expected)
    if any(tree is None for tree in trees):
        return False
    parsed = tuple(tree for tree in trees if tree is not None)
    return len(parsed) == len(expected) and VALIDATORS[case](parsed)


def main(arguments: Iterable[str]) -> int:
    values = tuple(arguments)
    if len(values) != 2 or not values[0].isdigit():
        return 2
    return 0 if validate(int(values[0]), Path(values[1])) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
