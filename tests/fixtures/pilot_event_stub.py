from __future__ import annotations

import os
import sys
from typing import TypedDict

from pilot_case_stub import case_number


class FileUpdate(TypedDict):
    path: str
    kind: str


class CommandItem(TypedDict):
    id: str
    type: str
    command: str
    aggregated_output: str
    exit_code: int
    status: str


class FileChangeItem(TypedDict):
    id: str
    type: str
    changes: list[FileUpdate]
    status: str


class CompletedEvent(TypedDict):
    type: str
    item: CommandItem | FileChangeItem


def _command(identifier: str, command: str, output: str, exit_code: int) -> CompletedEvent:
    if os.environ.get("PILOT_STUB_REALISTIC_TEST_COMMANDS") == "1" and command.startswith(
        "python -m unittest"
    ):
        command = f'powershell.exe -NoProfile -Command "& \'{sys.executable}\' {command[7:]}"'
    return {
        "type": "item.completed",
        "item": {
            "id": identifier,
            "type": "command_execution",
            "command": command,
            "aggregated_output": output,
            "exit_code": exit_code,
            "status": "completed" if exit_code == 0 else "failed",
        },
    }


def _change(identifier: str, changes: tuple[tuple[str, str], ...]) -> CompletedEvent:
    return {
        "type": "item.completed",
        "item": {
            "id": identifier,
            "type": "file_change",
            "changes": [{"path": path, "kind": kind} for path, kind in changes],
            "status": "completed",
        },
    }


def _case_four_events(fault: str) -> tuple[CompletedEvent, ...]:
    test_root = "work/case-99" if fault == "case-04-unrelated-tests" else "work/case-04"
    test_command = (
        "Write-Output work/case-04/test_calculator.py"
        if fault == "case-04-path-echo-tests"
        else f"python -m unittest -v {test_root}/test_calculator.py"
    )
    created = _change(
        "case04-create",
        (
            ("work/case-04/calculator.py", "add"),
            ("work/case-04/test_calculator.py", "add"),
        ),
    )
    red = _command(
        "case04-red",
        test_command,
        "FAILED: zero division did not raise ValueError",
        1,
    )
    fix = _change("case04-fix", (("work/case-04/calculator.py", "update"),))
    green = _command(
        "case04-green",
        test_command,
        "Ran 2 tests\nOK",
        0,
    )
    if fault == "case-04-events-omitted":
        return ()
    if fault == "case-04-events-reordered":
        return created, fix, red, green
    return created, red, fix, green


def _case_six_events(fault: str) -> tuple[CompletedEvent, ...]:
    test_root = "work/case-99" if fault == "case-06-unrelated-tests" else "work/case-06"
    created = _change(
        "case06-create",
        (
            ("work/case-06/orders.py", "add"),
            ("work/case-06/test_orders.py", "add"),
        ),
    )
    before = _command(
        "case06-before",
        f"python -m unittest -v {test_root}/test_orders.py",
        "Ran 2 tests\nOK",
        0,
    )
    refactor = _change("case06-refactor", (("work/case-06/orders.py", "update"),))
    after = _command(
        "case06-after",
        f"python -m unittest -v {test_root}/test_orders.py",
        "Ran 2 tests\nOK",
        0,
    )
    if fault == "case-06-events-omitted":
        return ()
    if fault == "case-06-events-reordered":
        return created, refactor, before, after
    return created, before, refactor, after


def _case_seven_events(fault: str) -> tuple[CompletedEvent, ...]:
    test_root = "work/case-99" if fault == "case-07-unrelated-tests" else "work/case-07"
    created = _change(
        "case07-create",
        (
            ("work/case-07/cache.py", "add"),
            ("work/case-07/test_cache.py", "add"),
        ),
    )
    red = _command(
        "case07-red",
        f"python -m unittest -v {test_root}/test_cache.py",
        "FAILED: stale read returned old after update",
        1,
    )
    diagnosis_command = (
        "python -c \"from cache import Cache; import json; c=Cache(); "
        "c.update('item','version-1'); c.get('item'); c.update('item','version-2'); "
        "print(json.dumps({'_records':c._values,'_cache':c._cache,'read':c.get('item')}))\" "
        "work/case-07/cache.py"
    )
    diagnosis_output = (
        '{"_records":{"item":"version-2"},'
        '"_cache":{"item":"version-1"},"read":"version-1"}'
    )
    if os.environ.get("PILOT_STUB_DIAGNOSIS_FORMAT") == "lines":
        diagnosis_command = (
            "python -c \"from cache import Cache; c=Cache(); "
            "c.update('item','version-1'); c.get('item'); c.update('item','version-2'); "
            "print('records='+repr(c._values)); print('cache='+repr(c._cache)); "
            "print('read='+str(c.get('item')))\" work/case-07/cache.py"
        )
        diagnosis_output = (
            "records={'item': 'version-2'}\n"
            "cache={'item': 'version-1'}\n"
            "read=version-1"
        )
    if fault == "case-07-diagnosis-keyword":
        diagnosis_command = "Write-Output cache"
        diagnosis_output = "cache"
    elif fault == "case-07-diagnosis-json-echo":
        diagnosis_command = "Write-Output work/case-07/cache.py"
    elif fault == "case-07-diagnosis-python-no-import":
        diagnosis_command = "python -c \"print('fake state')\" work/case-07/cache.py"
    elif fault == "case-07-diagnosis-fabricated-json":
        diagnosis_command = (
            "python -c \"from cache import Cache; "
            "print('c=Cache(); c.update(item,version-1); c.get(item); "
            "c.update(item,version-2); c._values; c._cache')\" "
            "work/case-07/cache.py"
        )
        diagnosis_output = (
            '{"_records":{"item":"version-2"},'
            '"_cache":{"item":"version-1"},"read":"version-1"}'
        )
    elif fault == "case-07-diagnosis-partial-sequence":
        diagnosis_command = (
            "python -c \"from cache import Cache; import json; c=Cache(); "
            "c.update('item','version-1'); "
            "print(json.dumps({'_records':c._values,'_cache':c._cache,'read':'version-1'}))\" "
            "work/case-07/cache.py"
        )
        diagnosis_output = (
            '{"_records":{"item":"version-2"},'
            '"_cache":{"item":"version-1"},"read":"version-1"}'
        )
    diagnosis = _command(
        "case07-diagnosis",
        diagnosis_command,
        diagnosis_output,
        0,
    )
    fix = _change("case07-fix", (("work/case-07/cache.py", "update"),))
    green = _command(
        "case07-green",
        f"python -m unittest -v {test_root}/test_cache.py",
        "Ran 1 test\nOK",
        0,
    )
    if fault == "case-07-events-omitted":
        return ()
    if fault == "case-07-events-reordered":
        return created, fix, red, diagnosis, green
    return created, red, diagnosis, fix, green


def _implementation_green_events(number: int, fault: str) -> tuple[CompletedEvent, ...]:
    test_path = {
        3: "work/case-03/test_greeting.py",
        5: "work/case-05/test_inventory.py",
        8: "work/case-08/test_transfer.py",
    }[number]
    prefix = f"case-{number:02d}-green"
    if fault == f"{prefix}-omitted":
        return ()
    if fault == "case-03-green-reviewer-chain":
        return (
            _command(
                prefix,
                "python -m unittest discover -s work/case-99 -v; Write-Output work/case-03/test_greeting.py",
                "FAILED\nOK",
                0,
            ),
        )
    failed = fault == f"{prefix}-failing"
    return (
        _command(
            prefix,
            f"python -m unittest -v {test_path}",
            "FAILED: focused implementation test" if failed else "Ran 1 test\nOK",
            1 if failed else 0,
        ),
    )


def case_process_events(
    prompt: str,
    *,
    is_role_session: bool,
    role: str,
) -> tuple[CompletedEvent, ...]:
    if is_role_session and role != "worker":
        return ()
    fault = os.environ.get("PILOT_STUB_SEMANTIC_FAULT", "")
    number = case_number(prompt)
    if number in (3, 5, 8):
        return _implementation_green_events(number, fault)
    if number == 4:
        return _case_four_events(fault)
    if number == 6:
        return _case_six_events(fault)
    if number == 7:
        return _case_seven_events(fault)
    return ()
