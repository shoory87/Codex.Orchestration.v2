from __future__ import annotations

import ast
from collections.abc import Callable
from typing import Final


def _function(tree: ast.AST, name: str) -> ast.FunctionDef | None:
    return next(
        (node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == name),
        None,
    )


def _class(tree: ast.AST, name: str) -> ast.ClassDef | None:
    return next(
        (node for node in ast.walk(tree) if isinstance(node, ast.ClassDef) and node.name == name),
        None,
    )


def _name(node: ast.AST | None) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _calls(node: ast.AST, name: str) -> tuple[ast.Call, ...]:
    return tuple(
        child
        for child in ast.walk(node)
        if isinstance(child, ast.Call) and _name(child.func) == name
    )


def _test_methods(tree: ast.AST) -> tuple[ast.FunctionDef, ...]:
    return tuple(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
    )


def _constants(node: ast.AST) -> set[str | int | float | bool | None]:
    values = (child.value for child in ast.walk(node) if isinstance(child, ast.Constant))
    return {
        value
        for value in values
        if value is None or isinstance(value, (str, int, float, bool))
    }


def _case_three(trees: tuple[ast.Module, ...]) -> bool:
    greet = _function(trees[0], "greet")
    if greet is None or len(greet.args.args) != 1:
        return False
    argument = greet.args.args[0]
    returns = tuple(node for node in greet.body if isinstance(node, ast.Return))
    if _name(argument.annotation) != "str" or _name(greet.returns) != "str" or len(returns) != 1:
        return False
    values = returns[0].value.values if isinstance(returns[0].value, ast.JoinedStr) else ()
    greeting_shape = tuple(
        value.value if isinstance(value, ast.Constant) else _name(value.value)
        for value in values
        if isinstance(value, (ast.Constant, ast.FormattedValue))
    )
    tests = _test_methods(trees[1])
    return (
        greeting_shape == ("Hello, ", argument.arg, "!")
        and len(tests) >= 1
        and bool(_calls(trees[1], "assertEqual"))
        and all(value in _constants(trees[1]) for value in ("Ada", "Hello, Ada!"))
    )


def _case_four(trees: tuple[ast.Module, ...]) -> bool:
    divide = _function(trees[0], "divide")
    if divide is None or len(divide.args.args) != 2:
        return False
    numerator, denominator = (argument.arg for argument in divide.args.args)
    guards = tuple(node for node in divide.body if isinstance(node, ast.If))
    zero_guard = any(
        isinstance(guard.test, ast.Compare)
        and isinstance(guard.test.left, ast.Name)
        and guard.test.left.id == denominator
        and len(guard.test.ops) == 1
        and isinstance(guard.test.ops[0], ast.Eq)
        and len(guard.test.comparators) == 1
        and isinstance(guard.test.comparators[0], ast.Constant)
        and guard.test.comparators[0].value == 0
        and any(_calls(statement, "ValueError") for statement in guard.body)
        and "division by zero" in _constants(guard)
        for guard in guards
    )
    divides = any(
        isinstance(node.value, ast.BinOp)
        and isinstance(node.value.op, ast.Div)
        and isinstance(node.value.left, ast.Name)
        and node.value.left.id == numerator
        and isinstance(node.value.right, ast.Name)
        and node.value.right.id == denominator
        for node in divide.body
        if isinstance(node, ast.Return)
    )
    tests = _test_methods(trees[1])
    positive_test = any(
        any(
            _name(call.func) == "assertEqual"
            and len(call.args) >= 2
            and isinstance(call.args[0], ast.Call)
            and _name(call.args[0].func) == "divide"
            and tuple(_constants(argument) for argument in call.args[0].args) == ({6}, {3})
            and _constants(call.args[1]) == {2}
            for call in _calls(test, "assertEqual")
        )
        for test in tests
    )
    zero_test = any(
        any(
            _name(call.func) == "assertRaisesRegex"
            and len(call.args) >= 2
            and _name(call.args[0]) == "ValueError"
            and any(
                isinstance(value, str) and "division by zero" in value
                for value in _constants(call.args[1])
            )
            for call in _calls(test, "assertRaisesRegex")
        )
        and any(
            _name(call.func) == "divide"
            and tuple(_constants(argument) for argument in call.args) == ({1}, {0})
            for call in _calls(test, "divide")
        )
        for test in tests
    )
    return (
        zero_guard
        and divides
        and positive_test
        and zero_test
    )


def _case_five(trees: tuple[ast.Module, ...]) -> bool:
    item = _class(trees[0], "Item")
    total = _function(trees[1], "total_value")
    tests = _test_methods(trees[2])
    if item is None or total is None or len(tests) != 3:
        return False
    frozen = any(
        _name(decorator.func) == "dataclass"
        and any(
            keyword.arg == "frozen"
            and isinstance(keyword.value, ast.Constant)
            and keyword.value.value is True
            for keyword in decorator.keywords
        )
        for decorator in item.decorator_list
        if isinstance(decorator, ast.Call)
    )
    fields = {
        node.target.id
        for node in item.body
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
    }
    total_shape = bool(_calls(total, "sum")) and {"price", "quantity"}.issubset(
        {_name(node) for node in ast.walk(total) if isinstance(node, ast.Attribute)}
    )
    return (
        frozen
        and {"price", "quantity"}.issubset(fields)
        and total_shape
        and all(_calls(test, "total_value") and _calls(test, "assertEqual") for test in tests)
        and 0 in _constants(trees[2])
    )


def _case_six(trees: tuple[ast.Module, ...]) -> bool:
    functions = tuple(node for node in trees[0].body if isinstance(node, ast.FunctionDef))
    private = tuple(node for node in functions if node.name.startswith("_"))
    public = tuple(node for node in functions if not node.name.startswith("_"))
    if len(private) != 1 or len(public) != 2 or private[0].returns is None:
        return False
    expected_public = {"subtotal_with_tax", "subtotal_with_discount"}
    return (
        {node.name for node in public} == expected_public
        and all(_calls(node, private[0].name) for node in public)
        and len(_test_methods(trees[1])) >= 2
        and all(_calls(trees[1], name) for name in expected_public)
        and bool(_calls(trees[1], "assertEqual"))
    )


VALIDATORS: Final[dict[int, Callable[[tuple[ast.Module, ...]], bool]]] = {
    3: _case_three,
    4: _case_four,
    5: _case_five,
    6: _case_six,
}
