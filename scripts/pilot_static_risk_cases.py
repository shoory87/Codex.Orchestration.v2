from __future__ import annotations

import ast
from collections.abc import Callable
from typing import Final

from pilot_static_cases import _class, _constants, _function, _name, _test_methods


def _cache_regression(method: ast.FunctionDef) -> bool:
    cache_name = next(
        (
            target.id
            for statement in method.body
            if isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            and isinstance(statement.targets[0], ast.Name)
            and isinstance(statement.value, ast.Call)
            and _name(statement.value.func) == "Cache"
            for target in statement.targets
        ),
        "",
    )
    if not cache_name:
        return False
    calls = tuple(
        (index, call)
        for index, statement in enumerate(method.body)
        for call in ast.walk(statement)
        if isinstance(call, ast.Call)
    )
    updates = tuple(
        (index, call)
        for index, call in calls
        if isinstance(call.func, ast.Attribute)
        and call.func.attr == "update"
        and _name(call.func.value) == cache_name
        and len(call.args) >= 2
    )
    if len(updates) < 2:
        return False
    first_index, first = updates[0]
    second_index, second = updates[1]
    key = ast.dump(first.args[0], include_attributes=False)
    values_match = _constants(first.args[1]) == {"old"} and _constants(second.args[1]) == {"new"}
    primed = any(
        first_index < index < second_index
        and isinstance(call.func, ast.Attribute)
        and call.func.attr == "get"
        and _name(call.func.value) == cache_name
        and call.args
        and ast.dump(call.args[0], include_attributes=False) == key
        for index, call in calls
    )
    asserted = any(
        index > second_index
        and isinstance(call.func, ast.Attribute)
        and call.func.attr == "assertEqual"
        and len(call.args) >= 2
        and isinstance(call.args[0], ast.Call)
        and isinstance(call.args[0].func, ast.Attribute)
        and call.args[0].func.attr == "get"
        and _name(call.args[0].func.value) == cache_name
        and call.args[0].args
        and ast.dump(call.args[0].args[0], include_attributes=False) == key
        and _constants(call.args[1]) == {"new"}
        for index, call in calls
    )
    return values_match and primed and asserted


def _case_seven(trees: tuple[ast.Module, ...]) -> bool:
    cache = _class(trees[0], "Cache")
    update = _function(cache, "update") if cache else None
    get = _function(cache, "get") if cache else None
    if update is None or get is None:
        return False
    invalidates = any(
        isinstance(call.func, ast.Attribute)
        and call.func.attr in {"pop", "clear", "__delitem__"}
        and isinstance(call.func.value, ast.Attribute)
        and _name(call.func.value.value) == "self"
        and call.func.value.attr in {"_cache", "cache"}
        for call in ast.walk(update)
        if isinstance(call, ast.Call)
    )
    updates_backing = any(
        isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Subscript)
        for node in ast.walk(update)
    )
    caches_read = any(
        isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Subscript)
        for node in ast.walk(get)
    )
    return invalidates and updates_backing and caches_read and any(
        _cache_regression(method) for method in _test_methods(trees[1])
    )


RISK_VALIDATORS: Final[dict[int, Callable[[tuple[ast.Module, ...]], bool]]] = {
    7: _case_seven,
}
