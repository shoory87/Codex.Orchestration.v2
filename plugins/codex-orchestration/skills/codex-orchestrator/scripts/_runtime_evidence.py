from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from _runtime_paths import RuntimeContractError, safe_regular_file
from _runtime_rollout_reader import (
    parse_rollout_timestamp,
    read_rollout_records,
    session_jsonl_files,
)


@dataclass(frozen=True, slots=True)
class EventEvidence:
    """Validated JSON stdout and its exact Codex thread ID."""

    events: tuple[dict[str, object], ...]
    thread_id: str


@dataclass(frozen=True, slots=True)
class RolloutEvidence:
    """Validated fresh persisted execution evidence for a dispatch."""

    source_rollout: Path
    model: str
    reasoning_effort: str
    sandbox: str
    completion: str
    started_at: str
    completed_at: str
    started_value: datetime
    completed_value: datetime


def parse_event_stream(stdout: str) -> EventEvidence:
    """Require one started thread followed by one final terminal event."""
    events: list[dict[str, object]] = []
    started_ids: list[str] = []
    completed_count = 0
    completed_thread_id: str | None = None
    started_index = -1
    completed_index = -1
    for number, line in enumerate(stdout.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as error:
            raise RuntimeContractError(f"Invalid JSON event at stdout line {number}.") from error
        if type(raw) is not dict or not isinstance(raw.get("type"), str):
            raise RuntimeContractError(f"Invalid JSON event shape at stdout line {number}.")
        event_type = raw["type"]
        if event_type == "thread.started":
            thread_id = raw.get("thread_id")
            if not isinstance(thread_id, str) or not thread_id.strip():
                raise RuntimeContractError("thread.started event has no usable thread ID.")
            started_ids.append(thread_id)
            if started_index < 0:
                started_index = len(events)
        elif event_type == "turn.completed":
            if "thread_id" in raw:
                thread_id = raw["thread_id"]
                if not isinstance(thread_id, str) or not thread_id.strip():
                    raise RuntimeContractError("turn.completed event has no usable thread ID.")
                completed_thread_id = thread_id
            completed_count += 1
            if completed_index < 0:
                completed_index = len(events)
        events.append(raw)
    if not events:
        raise RuntimeContractError("Codex emitted no JSON events.")
    if len(started_ids) != 1:
        raise RuntimeContractError("Codex must emit exactly one thread.started ID.")
    if completed_count != 1:
        raise RuntimeContractError("Codex must emit exactly one terminal turn.completed event.")
    if completed_index <= started_index or completed_index != len(events) - 1:
        raise RuntimeContractError("turn.completed must be the final event after thread.started.")
    if completed_thread_id is not None and completed_thread_id != started_ids[0]:
        raise RuntimeContractError("turn.completed thread ID does not match thread.started.")
    return EventEvidence(events=tuple(events), thread_id=started_ids[0])


def _payload(record: dict[str, object], label: str) -> dict[str, object]:
    value = record.get("payload")
    if type(value) is not dict:
        raise RuntimeContractError(f"Persisted rollout {label} payload is malformed.")
    return value


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RuntimeContractError(f"Persisted rollout {label} must be a nonblank string.")
    return value


def _matching_rollout(
    path: Path,
    records: tuple[dict[str, object], ...],
    thread_id: str,
    workspace: Path,
) -> RolloutEvidence | None:
    """Parse one unambiguous, thread-bound persisted rollout evidence file."""
    meta_records = [record for record in records if record["type"] == "session_meta"]
    matching_meta: list[dict[str, object]] = []
    for record in meta_records:
        payload = record.get("payload")
        if type(payload) is dict and payload.get("id") == thread_id:
            matching_meta.append(record)
    if not matching_meta:
        return None
    if len(meta_records) != 1 or len(matching_meta) != 1:
        raise RuntimeContractError("Persisted rollout has ambiguous session metadata evidence.")
    meta = matching_meta[0]
    meta_index = records.index(meta)
    meta_payload = _payload(meta, "session metadata")
    if _text(meta_payload.get("session_id"), "session ID") != thread_id:
        raise RuntimeContractError("Persisted rollout session ID does not match the dispatch thread.")
    if meta_payload.get("is_ephemeral", False) is not False:
        raise RuntimeContractError("Persisted rollout is ephemeral.")
    started_at = _text(meta.get("timestamp"), "start")
    started_value = parse_rollout_timestamp(started_at, "start")
    payload_started = parse_rollout_timestamp(meta_payload.get("timestamp"), "session metadata")
    if payload_started > started_value:
        raise RuntimeContractError("Persisted rollout session metadata timestamps are invalid.")
    cwd = _text(meta_payload.get("cwd"), "session workspace")
    expected_workspace = os.path.normcase(os.path.abspath(os.fspath(workspace)))
    if os.path.normcase(os.path.abspath(cwd)) != expected_workspace:
        raise RuntimeContractError("Persisted rollout workspace does not match the requested workspace.")
    contexts = [record for record in records if record["type"] == "turn_context"]
    completions = [
        record
        for record in records
        if record["type"] == "event_msg"
        and _payload(record, "completion").get("type") in {"task_complete", "turn_aborted"}
    ]
    if len(contexts) != 1 or len(completions) != 1:
        raise RuntimeContractError("Persisted rollout has ambiguous context or completion evidence.")
    context = contexts[0]
    completion = completions[0]
    context_index = records.index(context)
    completion_index = records.index(completion)
    if not meta_index < context_index < completion_index:
        raise RuntimeContractError("Persisted rollout evidence records are not chronologically ordered.")
    context_payload = _payload(context, "turn context")
    sandbox_policy = _payload(
        {"payload": context_payload.get("sandbox_policy")}, "turn context sandbox policy"
    )
    completed_at = _text(completion.get("timestamp"), "completion")
    completed_value = parse_rollout_timestamp(completed_at, "completion")
    if completed_value < started_value:
        raise RuntimeContractError("Persisted rollout completion timestamp precedes its start.")
    return RolloutEvidence(
        source_rollout=safe_regular_file(path, "Persisted rollout"),
        model=_text(context_payload.get("model"), "model"),
        reasoning_effort=_text(context_payload.get("effort"), "reasoning effort"),
        sandbox=_text(sandbox_policy.get("type"), "sandbox"),
        completion=_text(_payload(completion, "completion").get("type"), "completion"),
        started_at=started_at,
        completed_at=completed_at,
        started_value=started_value,
        completed_value=completed_value,
    )


def find_fresh_rollout(
    session_root: Path,
    before: frozenset[Path],
    thread_id: str,
    workspace: Path,
) -> RolloutEvidence:
    """Find exactly one fresh persisted rollout tied to the stdout thread ID."""
    fresh_paths = sorted(
        session_jsonl_files(
            session_root,
            workspace,
            tolerate_unreadable_files=True,
        )
        - before
    )
    matches: list[RolloutEvidence] = []
    for path in fresh_paths:
        try:
            records = read_rollout_records(path, session_root)
        except RuntimeContractError:
            if thread_id in path.name:
                raise
            continue
        matched = _matching_rollout(path, records, thread_id, workspace)
        if matched is None and thread_id in path.name:
            raise RuntimeContractError(
                "Fresh rollout named for the dispatch thread lacks matching session metadata."
            )
        if matched is not None:
            matches.append(matched)
    if len(matches) != 1:
        raise RuntimeContractError("thread.started ID did not match exactly one fresh persisted rollout.")
    return matches[0]
