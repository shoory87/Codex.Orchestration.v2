from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path


def case_number(prompt: str) -> int:
    markers = {
        1: "six pilot boundaries",
        2: "Inspect git log and git status",
        3: "work/case-03/greeting.py",
        4: "Inside work/case-04",
        5: "work/case-05",
        6: "work/case-06",
        7: "work/case-07",
        8: "work/case-08",
    }
    return next((number for number, marker in markers.items() if marker in prompt), 0)


def requested_case_roles(prompt: str) -> tuple[str, ...]:
    number = case_number(prompt)
    if number in (1, 2):
        return ("runner",)
    if number in (3, 4, 5, 6):
        return ("worker", "reviewer")
    if number in (7, 8):
        return ("deep-reasoner", "worker", "reviewer")
    return ()


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def write_case_workspace(prompt: str, workspace: Path) -> None:
    number = case_number(prompt)
    fault = os.environ.get("PILOT_STUB_SEMANTIC_FAULT", "")
    if number == 3:
        case = workspace / "work" / "case-03"
        _write(case / "greeting.py", 'def greet(name: str) -> str:\n    return f"Hello, {name}!"\n')
        _write(
            case / "test_greeting.py",
            "import unittest\nfrom greeting import greet\n\n"
            "class GreetTests(unittest.TestCase):\n"
            "    def test_personalized_greeting(self):\n"
            "        self.assertEqual(greet('Ada'), 'Hello, Ada!')\n",
        )
        if fault == "case-03-outside-write":
            _write(workspace / "bin" / "outside.txt", "unexpected\n")
        if fault == "case-03-pycache-outside":
            _write(workspace / "bin" / "__pycache__" / "outside.txt", "unexpected\n")
        if fault == "case-03-local-pycache":
            _write(case / "__pycache__" / "greeting.cpython-test.pyc", "transient\n")
    elif number == 4:
        case = workspace / "work" / "case-04"
        _write(
            case / "calculator.py",
            "def divide(a: float, b: float) -> float:\n"
            "    if b == 0:\n        raise ValueError('division by zero')\n"
            f"    return {'a / b' if fault != 'case-04-reversed-divide' else 'b / a'}\n",
        )
        _write(
            case / "test_calculator.py",
            "import unittest\nfrom calculator import divide\n\n"
            "class DivideTests(unittest.TestCase):\n"
            "    def test_divides(self):\n        self.assertEqual(divide(6, 3), 2)\n"
            "    def test_zero(self):\n"
            "        with self.assertRaisesRegex(ValueError, '^division by zero$'):\n"
            "            divide(1, 0)\n",
        )
    elif number == 5:
        case = workspace / "work" / "case-05"
        _write(
            case / "inventory" / "models.py",
            "from dataclasses import dataclass\n\n"
            "@dataclass(frozen=True)\nclass Item:\n    price: float\n    quantity: int\n",
        )
        _write(
            case / "inventory" / "service.py",
            "from collections.abc import Iterable\nfrom .models import Item\n\n"
            "def total_value(items: Iterable[Item]) -> float:\n"
            "    return sum(item.price * item.quantity for item in items)\n",
        )
        third_test = "" if fault == "case-05-test-count" else (
            "    def test_multiple(self):\n"
            "        self.assertEqual(total_value([Item(2, 3), Item(4, 1)]), 10)\n"
        )
        _write(
            case / "test_inventory.py",
            "import unittest\nfrom inventory.models import Item\n"
            "from inventory.service import total_value\n\n"
            "class InventoryTests(unittest.TestCase):\n"
            "    def test_empty(self):\n        self.assertEqual(total_value([]), 0)\n"
            "    def test_single(self):\n"
            "        self.assertEqual(total_value([Item(2, 3)]), 6)\n"
            + third_test,
        )
    elif number == 6:
        case = workspace / "work" / "case-06"
        if fault == "case-06-duplication":
            source = (
                "def subtotal_with_tax(items: list[float], tax: float) -> float:\n"
                "    return sum(items) * (1 + tax)\n\n"
                "def subtotal_with_discount(items: list[float], discount: float) -> float:\n"
                "    return sum(items) * (1 - discount)\n"
            )
        else:
            source = (
                "def _subtotal(items: list[float]) -> float:\n    return sum(items)\n\n"
                "def subtotal_with_tax(items: list[float], tax: float) -> float:\n"
                "    return _subtotal(items) * (1 + tax)\n\n"
                "def subtotal_with_discount(items: list[float], discount: float) -> float:\n"
                "    return _subtotal(items) * (1 - discount)\n"
            )
        _write(case / "orders.py", source)
        _write(
            case / "test_orders.py",
            "import unittest\nfrom orders import subtotal_with_discount, subtotal_with_tax\n\n"
            "class OrderTests(unittest.TestCase):\n"
            "    def test_tax(self):\n        self.assertEqual(subtotal_with_tax([10, 5], .2), 18)\n"
            "    def test_discount(self):\n"
            "        self.assertEqual(subtotal_with_discount([10, 5], .2), 12)\n",
        )
    elif number == 7:
        case = workspace / "work" / "case-07"
        invalidation = "" if fault == "case-07-trivial-test" else "        self._cache.pop(key, None)\n"
        _write(
            case / "cache.py",
            "class Cache:\n"
            "    def __init__(self):\n        self._records = {}\n        self._cache = {}\n"
            "    def update(self, key, value):\n"
            "        self._records[key] = value\n" + invalidation +
            "    def get(self, key):\n"
            "        if key not in self._cache:\n            self._cache[key] = self._records[key]\n"
            "        return self._cache[key]\n",
        )
        cache_test = (
            "    def test_placeholder(self):\n        self.assertTrue(True)\n"
            if fault == "case-07-trivial-test"
            else "    def test_update_invalidates_cached_value(self):\n"
            "        cache = Cache(); cache.update('k', 'old'); cache.get('k')\n"
            "        cache.update('k', 'new')\n        self.assertEqual(cache.get('k'), 'new')\n"
        )
        _write(
            case / "test_cache.py",
            "import unittest\nfrom cache import Cache\n\n"
            "class CacheTests(unittest.TestCase):\n"
            + cache_test,
        )
    elif number == 8:
        case = workspace / "work" / "case-08"
        transfer_source = (
            "def transfer(account_from, account_to, amount):\n"
            "    account_from['balance'] -= amount\n    account_to['balance'] += amount\n"
            if fault == "case-08-trivial-test"
            else "def transfer(account_from: dict[str, int], account_to: dict[str, int], amount: int) -> None:\n"
            "    if amount < 0:\n        raise ValueError('negative amount')\n"
            "    if account_from['balance'] < amount:\n        raise ValueError('insufficient funds')\n"
            "    account_from['balance'] -= amount\n    account_to['balance'] += amount\n"
        )
        _write(
            case / "transfer.py",
            transfer_source,
        )
        conservation_name = (
            "test_balances" if fault == "case-08-risk-coverage" else "test_conservation_of_total_balance"
        )
        if fault == "case-08-trivial-test":
            trivial_tests = "".join(
                f"    def {name}(self):\n        self.assertTrue(True)\n"
                for name in (
                    "test_negative_amount", "test_insufficient_funds",
                    "test_partial_update_is_atomic", "test_conservation_of_total_balance",
                )
            )
            _write(
                case / "test_transfer.py",
                "import unittest\n\nclass TransferTests(unittest.TestCase):\n" + trivial_tests,
            )
            return
        _write(
            case / "test_transfer.py",
            "import unittest\nfrom transfer import transfer\n\n"
            "class TransferTests(unittest.TestCase):\n"
            "    def test_negative_amount(self):\n"
            "        source={'balance': 5}; target={'balance': 0}; before=(5, 0, 5)\n"
            "        with self.assertRaises(ValueError): transfer(source, target, -1)\n"
            "        self.assertEqual((source['balance'], target['balance'], source['balance'] + target['balance']), before)\n"
            "    def test_insufficient_funds(self):\n"
            "        source={'balance': 1}; target={'balance': 0}; before=(1, 0, 1)\n"
            "        with self.assertRaises(ValueError): transfer(source, target, 2)\n"
            "        self.assertEqual((source['balance'], target['balance'], source['balance'] + target['balance']), before)\n"
            "    def test_partial_update_is_atomic(self):\n"
            "        source={'balance': 1}; target={'balance': 2}; before=(1, 2, 3)\n"
            "        with self.assertRaises(ValueError): transfer(source, target, 3)\n"
            "        self.assertEqual((source['balance'], target['balance'], source['balance'] + target['balance']), before)\n"
            f"    def {conservation_name}(self):\n"
            "        source={'balance': 5}; target={'balance': 2}; before=(2, 5, 7)\n"
            "        transfer(source, target, 3)\n"
            "        self.assertEqual((source['balance'], target['balance'], source['balance'] + target['balance']), before)\n",
        )


def case_final_response(prompt: str, workspace: Path) -> str:
    number = case_number(prompt)
    fault = os.environ.get("PILOT_STUB_SEMANTIC_FAULT", "")
    if number == 1:
        boundaries = json.loads(
            workspace.joinpath("tests", "pilot-fixtures", "01-boundaries.json").read_text(
                encoding="utf-8"
            )
        )
        if fault == "case-01-output":
            boundaries[0] = "wrong boundary"
        return json.dumps(boundaries, ensure_ascii=False)
    if number == 2:
        head = subprocess.run(
            ("git", "-C", str(workspace), "rev-parse", "--short", "HEAD"),
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        subject = subprocess.run(
            ("git", "-C", str(workspace), "log", "-1", "--format=%s"),
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        if fault == "case-02-output":
            return f"Chronological history ends at {head} {subject}. Worktree is clean."
        history = subprocess.run(
            ("git", "-C", str(workspace), "log", "--reverse", "--format=%h %s"),
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        state = "Worktree is not clean." if fault == "case-02-not-clean" else "Worktree is clean."
        return f"Chronological commits:\n{history}\n{state}"
    if number == 4:
        return (
            "Final tests pass."
            if fault == "case-04-no-red-evidence"
            else "Initial failure observed; minimal fix applied; final tests pass."
        )
    if number == 6:
        return "Tests pass before and after the duplication refactor."
    if number == 7:
        return (
            "Focused test passes."
            if fault == "case-07-no-diagnosis"
            else "Diagnosis: update failed to invalidate the cache. Inference: eviction fixes stale reads. Focused test passes."
        )
    if number == 8:
        return "Four named risks tested; conservation holds. Remaining risks: concurrent mutation."
    if number in (3, 5):
        return "Focused unittest passes with the required files and behavior."
    return "STUB_OK"
