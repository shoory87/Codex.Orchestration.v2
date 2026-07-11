from __future__ import annotations

import os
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
    created = _change(
        "case04-create",
        (
            ("work/case-04/calculator.py", "add"),
            ("work/case-04/test_calculator.py", "add"),
        ),
    )
    red = _command(
        "case04-red",
        "python -m unittest discover -s work/case-04 -v",
        "FAILED: zero division did not raise ValueError",
        1,
    )
    fix = _change("case04-fix", (("work/case-04/calculator.py", "update"),))
    green = _command(
        "case04-green",
        "python -m unittest discover -s work/case-04 -v",
        "Ran 2 tests\nOK",
        0,
    )
    if fault == "case-04-events-omitted":
        return ()
    if fault == "case-04-events-reordered":
        return created, fix, red, green
    return created, red, fix, green


def _case_six_events(fault: str) -> tuple[CompletedEvent, ...]:
    created = _change(
        "case06-create",
        (
            ("work/case-06/orders.py", "add"),
            ("work/case-06/test_orders.py", "add"),
        ),
    )
    before = _command(
        "case06-before",
        "python -m unittest discover -s work/case-06 -v",
        "Ran 2 tests\nOK",
        0,
    )
    refactor = _change("case06-refactor", (("work/case-06/orders.py", "update"),))
    after = _command(
        "case06-after",
        "python -m unittest discover -s work/case-06 -v",
        "Ran 2 tests\nOK",
        0,
    )
    if fault == "case-06-events-omitted":
        return ()
    if fault == "case-06-events-reordered":
        return created, refactor, before, after
    return created, before, refactor, after


def _case_seven_events(fault: str) -> tuple[CompletedEvent, ...]:
    created = _change(
        "case07-create",
        (
            ("work/case-07/cache.py", "add"),
            ("work/case-07/test_cache.py", "add"),
        ),
    )
    red = _command(
        "case07-red",
        "python -m unittest discover -s work/case-07 -v",
        "FAILED: stale read returned old after update",
        1,
    )
    diagnosis = _command(
        "case07-diagnosis",
        "Get-Content work/case-07/cache.py",
        "Cache diagnosis: update does not invalidate the cached value.",
        0,
    )
    fix = _change("case07-fix", (("work/case-07/cache.py", "update"),))
    green = _command(
        "case07-green",
        "python -m unittest discover -s work/case-07 -v",
        "Ran 1 test\nOK",
        0,
    )
    if fault == "case-07-events-omitted":
        return ()
    if fault == "case-07-events-reordered":
        return created, fix, red, diagnosis, green
    return created, red, diagnosis, fix, green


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
    if number == 4:
        return _case_four_events(fault)
    if number == 6:
        return _case_six_events(fault)
    if number == 7:
        return _case_seven_events(fault)
    return ()
