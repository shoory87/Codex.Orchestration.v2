from __future__ import annotations

import ast
from collections.abc import Callable
from typing import Final

from pilot_static_cases import _calls, _constants, _function, _name, _test_methods


def _balance_ref(node: ast.AST, owner: str) -> bool:
    return (
        isinstance(node, ast.Subscript)
        and _name(node.value) == owner
        and _constants(node.slice) == {"balance"}
    )


def _int_value(node: ast.AST) -> int | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, int):
        return node.value
    if (
        isinstance(node, ast.UnaryOp)
        and isinstance(node.op, ast.USub)
        and isinstance(node.operand, ast.Constant)
        and isinstance(node.operand.value, int)
    ):
        return -node.operand.value
    return None


def _dict_balance(node: ast.AST) -> int | None:
    if not isinstance(node, ast.Dict):
        return None
    for key, value in zip(node.keys, node.values, strict=True):
        if key is not None and _constants(key) == {"balance"}:
            return _int_value(value)
    return None


def _fixtures(method: ast.FunctionDef) -> dict[str, int]:
    return {
        statement.targets[0].id: balance
        for statement in method.body
        if isinstance(statement, ast.Assign)
        and len(statement.targets) == 1
        and isinstance(statement.targets[0], ast.Name)
        and (balance := _dict_balance(statement.value)) is not None
    }


def _tuple_value(node: ast.AST) -> tuple[int, ...] | None:
    if not isinstance(node, ast.Tuple):
        return None
    values = tuple(_int_value(element) for element in node.elts)
    return tuple(value for value in values if value is not None) if all(
        value is not None for value in values
    ) else None


def _expected_value(method: ast.FunctionDef, node: ast.AST) -> tuple[int, ...] | None:
    direct = _tuple_value(node)
    if direct is not None:
        return direct
    if not isinstance(node, ast.Name):
        return None
    return next(
        (
            value
            for statement in method.body
            if isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            and _name(statement.targets[0]) == node.id
            and (value := _tuple_value(statement.value)) is not None
        ),
        None,
    )


def _actual_state(node: ast.AST, source: str, target: str) -> bool:
    return (
        isinstance(node, ast.Tuple)
        and len(node.elts) == 3
        and _balance_ref(node.elts[0], source)
        and _balance_ref(node.elts[1], target)
        and isinstance(node.elts[2], ast.BinOp)
        and isinstance(node.elts[2].op, ast.Add)
        and _balance_ref(node.elts[2].left, source)
        and _balance_ref(node.elts[2].right, target)
    )


def _state_asserted(
    method: ast.FunctionDef,
    source: str,
    target: str,
    expected: tuple[int, int, int],
    after: int,
) -> bool:
    return any(
        len(call.args) >= 2
        and _actual_state(call.args[0], source, target)
        and _expected_value(method, call.args[1]) == expected
        and ast.dump(call.args[0], include_attributes=False)
        != ast.dump(call.args[1], include_attributes=False)
        for index, statement in enumerate(method.body)
        if index > after
        for call in _calls(statement, "assertEqual")
    )


def _exception_transfer(method: ast.FunctionDef) -> tuple[int, tuple[ast.AST, ...]] | None:
    for index, statement in enumerate(method.body):
        if isinstance(statement, ast.With):
            raises = any(
                isinstance(item.context_expr, ast.Call)
                and _name(item.context_expr.func) == "assertRaises"
                and any(_name(argument) == "ValueError" for argument in item.context_expr.args)
                for item in statement.items
            )
            direct = next(
                (
                    child.value
                    for child in statement.body
                    if isinstance(child, ast.Expr)
                    and isinstance(child.value, ast.Call)
                    and _name(child.value.func) == "transfer"
                ),
                None,
            )
            if raises and direct is not None:
                return index, tuple(direct.args)
        if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
            call = statement.value
            if (
                _name(call.func) == "assertRaises"
                and len(call.args) >= 5
                and _name(call.args[0]) == "ValueError"
                and _name(call.args[1]) == "transfer"
            ):
                return index, tuple(call.args[2:])
    return None


def _plain_transfer(method: ast.FunctionDef) -> tuple[int, tuple[ast.AST, ...]] | None:
    return next(
        (
            (index, tuple(statement.value.args))
            for index, statement in enumerate(method.body)
            if isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Call)
            and _name(statement.value.func) == "transfer"
        ),
        None,
    )


def _failure_test(method: ast.FunctionDef, amount_rule: Callable[[int, int], bool]) -> bool:
    fixtures = _fixtures(method)
    transfer = _exception_transfer(method)
    if transfer is None or len(transfer[1]) < 3:
        return False
    index, arguments = transfer
    source, target = _name(arguments[0]), _name(arguments[1])
    amount = _int_value(arguments[2])
    if source not in fixtures or target not in fixtures or amount is None:
        return False
    expected = (fixtures[source], fixtures[target], fixtures[source] + fixtures[target])
    return amount_rule(amount, fixtures[source]) and _state_asserted(
        method, source, target, expected, index
    )


def _success_test(method: ast.FunctionDef) -> bool:
    fixtures = _fixtures(method)
    transfer = _plain_transfer(method)
    if transfer is None or len(transfer[1]) < 3:
        return False
    index, arguments = transfer
    source, target = _name(arguments[0]), _name(arguments[1])
    amount = _int_value(arguments[2])
    if source not in fixtures or target not in fixtures or amount is None:
        return False
    expected = (
        fixtures[source] - amount,
        fixtures[target] + amount,
        fixtures[source] + fixtures[target],
    )
    return 0 <= amount <= fixtures[source] and _state_asserted(
        method, source, target, expected, index
    )


def _exact_mutations(transfer: ast.FunctionDef, source: str, target: str, amount: str) -> bool:
    mutations = tuple(node for node in ast.walk(transfer) if isinstance(node, ast.AugAssign))
    direct = tuple(node for node in transfer.body if isinstance(node, ast.AugAssign))
    assigned_subscripts = tuple(
        target_node
        for node in ast.walk(transfer)
        if isinstance(node, ast.Assign)
        for target_node in node.targets
        if isinstance(target_node, ast.Subscript)
        and _name(target_node.value) in {source, target}
    )
    if len(mutations) != 2 or len(direct) != 2 or assigned_subscripts:
        return False
    debit = next((node for node in mutations if isinstance(node.op, ast.Sub)), None)
    credit = next((node for node in mutations if isinstance(node.op, ast.Add)), None)
    return (
        debit is not None
        and credit is not None
        and _balance_ref(debit.target, source)
        and _name(debit.value) == amount
        and _balance_ref(credit.target, target)
        and _name(credit.value) == amount
    )


def _ordered_comparison(
    node: ast.AST,
    lower: Callable[[ast.AST], bool],
    upper: Callable[[ast.AST], bool],
) -> bool:
    return (
        isinstance(node, ast.Compare)
        and len(node.ops) == 1
        and len(node.comparators) == 1
        and (
            isinstance(node.ops[0], ast.Lt) and lower(node.left) and upper(node.comparators[0])
            or isinstance(node.ops[0], ast.Gt) and lower(node.comparators[0]) and upper(node.left)
        )
    )


def _case_eight(trees: tuple[ast.Module, ...]) -> bool:
    transfer = _function(trees[0], "transfer")
    if transfer is None or len(transfer.args.args) < 3:
        return False
    source, target, amount = (argument.arg for argument in transfer.args.args[:3])
    guards = tuple(
        (index, node)
        for index, node in enumerate(transfer.body)
        if isinstance(node, ast.If)
        and any(
            isinstance(statement, ast.Raise)
            and isinstance(statement.exc, ast.Call)
            and _name(statement.exc.func) == "ValueError"
            for statement in node.body
        )
    )
    if len(guards) < 2 or not _exact_mutations(transfer, source, target, amount):
        return False
    negative_guard = any(
        _ordered_comparison(guard.test, lambda node: _name(node) == amount, lambda node: _int_value(node) == 0)
        for _, guard in guards
    )
    insufficient_guard = any(
        _ordered_comparison(guard.test, lambda node: _balance_ref(node, source), lambda node: _name(node) == amount)
        for _, guard in guards
    )
    methods = {method.name: method for method in _test_methods(trees[1])}
    required = {
        "test_negative_amount",
        "test_insufficient_funds",
        "test_partial_update_is_atomic",
        "test_conservation_of_total_balance",
    }
    return (
        negative_guard
        and insufficient_guard
        and max(index for index, _ in guards)
        < min(index for index, node in enumerate(transfer.body) if isinstance(node, ast.AugAssign))
        and required.issubset(methods)
        and _failure_test(methods["test_negative_amount"], lambda value, _: value < 0)
        and _failure_test(methods["test_insufficient_funds"], lambda value, balance: value > balance)
        and _failure_test(methods["test_partial_update_is_atomic"], lambda value, balance: value > balance)
        and _success_test(methods["test_conservation_of_total_balance"])
    )


TRANSFER_VALIDATORS: Final[dict[int, Callable[[tuple[ast.Module, ...]], bool]]] = {
    8: _case_eight,
}
