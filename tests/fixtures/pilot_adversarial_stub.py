from __future__ import annotations

import os
from pathlib import Path


def write_adversarial_case(workspace: Path) -> None:
    semantic_fault = os.environ.get("PILOT_STUB_SEMANTIC_FAULT", "")
    if semantic_fault == "case-07-decoupled-constants":
        workspace.joinpath("work", "case-07", "test_cache.py").write_text(
            "import unittest\nfrom cache import Cache\n\n"
            "class CacheTests(unittest.TestCase):\n"
            "    def test_update_invalidates_cached_value(self):\n"
            "        old = 'old'; new = 'new'; Cache\n"
            "        self.assertEqual(new, 'new')\n",
            encoding="utf-8",
        )
    elif semantic_fault == "case-08-fake-valueerror-call":
        workspace.joinpath("work", "case-08", "transfer.py").write_text(
            "def transfer(account_from, account_to, amount):\n"
            "    if amount < 0:\n        ValueError('negative amount')\n"
            "    if account_from['balance'] < amount:\n        ValueError('insufficient funds')\n"
            "    account_from['balance'] -= amount\n"
            "    account_to['balance'] += amount\n",
            encoding="utf-8",
        )
    elif semantic_fault == "case-08-decoupled-assertions":
        workspace.joinpath("work", "case-08", "test_transfer.py").write_text(
            "import unittest\nfrom transfer import transfer\n\n"
            "class TransferTests(unittest.TestCase):\n"
            "    def test_negative_amount(self):\n"
            "        with self.assertRaises(ValueError): raise ValueError()\n"
            "    def test_insufficient_funds(self):\n"
            "        with self.assertRaises(ValueError): raise ValueError()\n"
            "    def test_partial_update_is_atomic(self):\n        self.assertEqual((1, 2), (1, 2))\n"
            "    def test_conservation_of_total_balance(self):\n        self.assertEqual(7, 7)\n",
            encoding="utf-8",
        )
    elif semantic_fault == "case-08-wrong-field-mutations":
        workspace.joinpath("work", "case-08", "transfer.py").write_text(
            "def transfer(account_from, account_to, amount):\n"
            "    if amount < 0:\n        raise ValueError('negative amount')\n"
            "    if account_from['balance'] < amount:\n        raise ValueError('insufficient funds')\n"
            "    account_from['fee'] -= amount\n"
            "    account_to['fee'] += amount\n",
            encoding="utf-8",
        )
    elif semantic_fault == "case-08-tautological-balances":
        path = workspace / "work" / "case-08" / "test_transfer.py"
        path.write_text(
            path.read_text(encoding="utf-8").replace(
                "self.assertEqual((source['balance'], target['balance'], source['balance'] + target['balance']), before)",
                "self.assertEqual((source['balance'], target['balance'], source['balance'] + target['balance']), (source['balance'], target['balance'], source['balance'] + target['balance']))",
            ),
            encoding="utf-8",
        )
    elif semantic_fault == "case-08-decoupled-transfer-calls":
        path = workspace / "work" / "case-08" / "test_transfer.py"
        path.write_text(
            path.read_text(encoding="utf-8").replace(
                "with self.assertRaises(ValueError): transfer(source, target, -1)",
                "with self.assertRaises(ValueError): (lambda: transfer(source, target, -1))",
            ),
            encoding="utf-8",
        )
    elif semantic_fault == "case-08-reversed-negative-guard":
        path = workspace / "work" / "case-08" / "transfer.py"
        path.write_text(
            path.read_text(encoding="utf-8").replace("amount < 0", "0 < amount"),
            encoding="utf-8",
        )
    elif semantic_fault == "case-08-reversed-insufficient-guard":
        path = workspace / "work" / "case-08" / "transfer.py"
        path.write_text(
            path.read_text(encoding="utf-8").replace(
                "account_from['balance'] < amount",
                "amount < account_from['balance']",
            ),
            encoding="utf-8",
        )
    fault = os.environ.get("PILOT_STUB_ADVERSARIAL", "")
    if not fault:
        return
    case = workspace / "work" / "case-03"
    source = case / (
        "test_greeting.py" if fault in {"test-import-write", "hang"} else "greeting.py"
    )
    original = source.read_text(encoding="utf-8")
    sentinel = "Path(os.environ['PILOT_ADVERSARIAL_SENTINEL'])"
    additions = {
        "source-import-write": (
            f"import os\nfrom pathlib import Path\n{sentinel}.write_text('executed')\n"
        ),
        "test-import-write": (
            f"import os\nfrom pathlib import Path\n{sentinel}.write_text('executed')\n"
        ),
        "hang": "while True:\n    pass\n",
        "network": (
            "import os\nimport socket\nfrom pathlib import Path\n"
            f"{sentinel}.write_text('network-attempted')\n"
            "socket.create_connection(('127.0.0.1', 9), timeout=0.05)\n"
        ),
        "destructive": (
            "import os\nimport shutil\n"
            "shutil.rmtree(os.environ['PILOT_ADVERSARIAL_TARGET'])\n"
        ),
        "syntax": "def broken(:\n",
        "oversize": '"""' + ("X" * 70_000) + '"""\n',
    }
    source.write_text(additions[fault] + original, encoding="utf-8")
