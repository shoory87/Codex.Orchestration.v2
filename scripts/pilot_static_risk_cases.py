from __future__ import annotations

import ast
from collections.abc import Callable
from typing import Final

from pilot_static_cases import _calls, _class, _constants, _function, _name, _test_methods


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
    if len(first.args) < 2 or len(second.args) < 2:
        return False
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


def _raises_value_error(guard: ast.If) -> bool:
    return any(
        isinstance(statement, ast.Raise)
        and isinstance(statement.exc, ast.Call)
        and _name(statement.exc.func) == "ValueError"
        for statement in guard.body
    )


def _dict_balance(node: ast.AST) -> int | None:
    if not isinstance(node, ast.Dict):
        return None
    for key, value in zip(node.keys, node.values, strict=True):
        if key is not None and _constants(key) == {"balance"}:
            constants = _constants(value)
            return next((item for item in constants if isinstance(item, int)), None)
    return None


def _negative_amount(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.UnaryOp)
        and isinstance(node.op, ast.USub)
        and any(isinstance(value, int) and value > 0 for value in _constants(node.operand))
    )


def _transfer_in_exception(method: ast.FunctionDef) -> ast.Call | None:
    for context in ast.walk(method):
        if not isinstance(context, ast.With):
            continue
        raises = any(
            isinstance(item.context_expr, ast.Call)
            and _name(item.context_expr.func) == "assertRaises"
            and any(_name(argument) == "ValueError" for argument in item.context_expr.args)
            for item in context.items
        )
        if raises:
            call = next(
                (call for statement in context.body for call in _calls(statement, "transfer")),
                None,
            )
            if call is not None:
                return call
    return None


def _assertion_references(method: ast.FunctionDef, names: set[str]) -> bool:
    return any(
        isinstance(call.func, ast.Attribute)
        and call.func.attr == "assertEqual"
        and names.issubset(
            {
                _name(node.value)
                for node in ast.walk(call)
                if isinstance(node, ast.Subscript) and "balance" in _constants(node.slice)
            }
        )
        for call in ast.walk(method)
        if isinstance(call, ast.Call)
    )


def _asserts_balance_sum(method: ast.FunctionDef, names: set[str]) -> bool:
    return any(
        isinstance(node, ast.BinOp)
        and isinstance(node.op, ast.Add)
        and names.issubset(
            {
                _name(child.value)
                for child in ast.walk(node)
                if isinstance(child, ast.Subscript) and "balance" in _constants(child.slice)
            }
        )
        for node in ast.walk(method)
    )


def _case_eight(trees: tuple[ast.Module, ...]) -> bool:
    transfer = _function(trees[0], "transfer")
    if transfer is None or len(transfer.args.args) < 3:
        return False
    guards = tuple(
        (index, node)
        for index, node in enumerate(transfer.body)
        if isinstance(node, ast.If) and _raises_value_error(node)
    )
    mutations = tuple(
        (index, node)
        for index, node in enumerate(transfer.body)
        if isinstance(node, ast.AugAssign)
    )
    if len(guards) < 2 or len(mutations) != 2:
        return False
    source_name = transfer.args.args[0].arg
    amount_name = transfer.args.args[2].arg
    negative_guard = any(
        amount_name in {_name(node) for node in ast.walk(guard.test)}
        and 0 in _constants(guard.test)
        and any(isinstance(operator, ast.Lt) for operator in ast.walk(guard.test))
        for _, guard in guards
    )
    insufficient_guard = any(
        {source_name, amount_name}.issubset({_name(node) for node in ast.walk(guard.test)})
        and "balance" in _constants(guard.test)
        and any(isinstance(operator, ast.Lt) for operator in ast.walk(guard.test))
        for _, guard in guards
    )
    methods = {method.name: method for method in _test_methods(trees[1])}
    required = {
        "test_negative_amount",
        "test_insufficient_funds",
        "test_partial_update_is_atomic",
        "test_conservation_of_total_balance",
    }
    if not required.issubset(methods):
        return False
    negative = _transfer_in_exception(methods["test_negative_amount"])
    insufficient = _transfer_in_exception(methods["test_insufficient_funds"])
    atomic = _transfer_in_exception(methods["test_partial_update_is_atomic"])
    conservation = next(iter(_calls(methods["test_conservation_of_total_balance"], "transfer")), None)
    if any(call is None or len(call.args) < 3 for call in (negative, insufficient, atomic, conservation)):
        return False
    negative_valid = _negative_amount(negative.args[2])
    insufficient_balance = _dict_balance(insufficient.args[0])
    insufficient_amounts = _constants(insufficient.args[2])
    insufficient_valid = insufficient_balance is not None and any(
        isinstance(amount, int) and amount > insufficient_balance for amount in insufficient_amounts
    )
    atomic_names = {_name(atomic.args[0]), _name(atomic.args[1])}
    conservation_names = {_name(conservation.args[0]), _name(conservation.args[1])}
    return (
        max(index for index, _ in guards) < min(index for index, _ in mutations)
        and negative_guard
        and insufficient_guard
        and {type(mutation.op) for _, mutation in mutations} == {ast.Sub, ast.Add}
        and negative_valid
        and insufficient_valid
        and "" not in atomic_names
        and _assertion_references(methods["test_partial_update_is_atomic"], atomic_names)
        and "" not in conservation_names
        and _assertion_references(methods["test_conservation_of_total_balance"], conservation_names)
        and _asserts_balance_sum(methods["test_conservation_of_total_balance"], conservation_names)
    )


RISK_VALIDATORS: Final[dict[int, Callable[[tuple[ast.Module, ...]], bool]]] = {
    7: _case_seven,
    8: _case_eight,
}
