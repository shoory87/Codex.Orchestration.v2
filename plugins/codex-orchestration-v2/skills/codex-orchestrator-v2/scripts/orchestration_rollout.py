"""Fresh persisted Codex rollout discovery and verification."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from orchestration_session_types import (
    SessionRolloutError,
    ThreadId,
    TimestampText,
)


@dataclass(frozen=True, slots=True)
class FileSnapshot:
    path: Path
    size: int
    modified_ns: int


@dataclass(frozen=True, slots=True)
class VerifiedRollout:
    path: Path
    thread_id: ThreadId
    model: str
    effort: str
    sandbox: str
    completion: str
    started_at: str
    completed_at: str
    ephemeral: bool


def snapshot_rollouts(root: Path) -> tuple[FileSnapshot, ...]:
    """Snapshot resolved rollout identity, size, and modification time."""
    if not root.is_dir():
        return ()
    snapshots: list[FileSnapshot] = []
    for path in root.rglob("*.jsonl"):
        if path.is_file():
            stat = path.stat()
            snapshots.append(
                FileSnapshot(
                    path=path.resolve(),
                    size=stat.st_size,
                    modified_ns=stat.st_mtime_ns,
                )
            )
    return tuple(snapshots)


def find_fresh_rollout(
    root: Path,
    snapshots: tuple[FileSnapshot, ...],
    thread_id: ThreadId,
) -> VerifiedRollout:
    """Bind exactly one fresh non-stale rollout to a stdout thread ID."""
    before = {snapshot.path: snapshot for snapshot in snapshots}
    candidates: list[VerifiedRollout] = []
    paths = root.rglob("*.jsonl") if root.is_dir() else ()
    for path in paths:
        resolved = path.resolve()
        snapshot = before.get(resolved)
        size = snapshot.size if snapshot is not None else 0
        stat = path.stat()
        if snapshot is not None and stat.st_size == size and stat.st_mtime_ns == snapshot.modified_ns:
            continue
        with path.open("rb") as stream:
            stream.seek(size)
            appended = stream.read()
        rollout = _parse_rollout(path, _parse_records(appended, path))
        if rollout is None:
            raise SessionRolloutError(reason=f"fresh rollout has no session_meta: {path}")
        if rollout.thread_id != thread_id:
            raise SessionRolloutError(reason=f"fresh unrelated rollout evidence: {path}")
        candidates.append(rollout)
    if len(candidates) != 1:
        raise SessionRolloutError(reason="expected exactly one fresh matching rollout")
    return candidates[0]


def timestamps_are_sequential(
    rollout: VerifiedRollout,
    previous_completed_at: TimestampText | None,
) -> bool:
    """Require forward timestamps and no overlap with the prior dispatch."""
    try:
        started = datetime.fromisoformat(rollout.started_at.replace("Z", "+00:00"))
        completed = datetime.fromisoformat(rollout.completed_at.replace("Z", "+00:00"))
    except ValueError:
        return False
    if previous_completed_at is None:
        return started <= completed
    try:
        previous = datetime.fromisoformat(str(previous_completed_at).replace("Z", "+00:00"))
    except ValueError:
        return False
    return previous <= started <= completed


def _parse_records(content: bytes, path: Path) -> list[dict]:
    try:
        text = content.decode("utf-8")
        records = [json.loads(line) for line in text.splitlines() if line.strip()]
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SessionRolloutError(reason=f"malformed appended rollout {path}: {error}") from error
    if any(not isinstance(record, dict) for record in records):
        raise SessionRolloutError(reason=f"rollout records must be JSON objects: {path}")
    return records


def _parse_rollout(path: Path, records: list[dict]) -> VerifiedRollout | None:
    meta_records = [record for record in records if record.get("type") == "session_meta"]
    if not meta_records:
        return None
    if len(meta_records) != 1:
        raise SessionRolloutError(reason=f"expected one session_meta record: {path}")
    meta = meta_records[0]
    payload = meta.get("payload")
    if not isinstance(payload, dict):
        raise SessionRolloutError(reason=f"session_meta payload must be an object: {path}")
    identity = payload.get("id")
    session_id = payload.get("session_id")
    if not isinstance(identity, str) or not identity.strip():
        raise SessionRolloutError(reason=f"session_meta id must be nonblank: {path}")
    if not isinstance(session_id, str) or not session_id.strip():
        raise SessionRolloutError(reason=f"session_meta session_id must be nonblank: {path}")
    if identity != session_id:
        raise SessionRolloutError(reason=f"conflicting rollout thread identities: {path}")
    contexts = [record for record in records if record.get("type") == "turn_context"]
    if len(contexts) != 1:
        raise SessionRolloutError(reason=f"expected one turn_context record: {path}")
    context = contexts[0]
    context_payload = context.get("payload")
    if not isinstance(context_payload, dict):
        raise SessionRolloutError(reason=f"turn_context payload must be an object: {path}")
    terminals: list[dict] = []
    for record in records:
        if record.get("type") != "event_msg":
            continue
        candidate_payload = record.get("payload")
        if not isinstance(candidate_payload, dict):
            raise SessionRolloutError(reason=f"event_msg payload must be an object: {path}")
        candidate_type = candidate_payload.get("type")
        if not isinstance(candidate_type, str):
            raise SessionRolloutError(reason=f"event_msg type must be a string: {path}")
        if candidate_type in {"task_complete", "turn_aborted"}:
            terminals.append(record)
    if len(terminals) != 1:
        raise SessionRolloutError(reason=f"expected one terminal completion record: {path}")
    completion = terminals[0]
    completion_payload = completion.get("payload")
    if not isinstance(completion_payload, dict):
        raise SessionRolloutError(reason=f"event_msg payload must be an object: {path}")
    sandbox_policy = context_payload.get("sandbox_policy")
    if not isinstance(sandbox_policy, dict):
        raise SessionRolloutError(reason=f"sandbox_policy must be an object: {path}")
    model = context_payload.get("model")
    effort = context_payload.get("effort")
    sandbox = sandbox_policy.get("type")
    terminal = completion_payload.get("type")
    started_at = meta.get("timestamp")
    completed_at = completion.get("timestamp")
    ephemeral = payload.get("is_ephemeral", False)
    if not all(isinstance(value, str) for value in (model, effort, sandbox, terminal, started_at, completed_at)):
        raise SessionRolloutError(reason=f"rollout tuple and timestamps must be strings: {path}")
    if not isinstance(ephemeral, bool):
        raise SessionRolloutError(reason=f"is_ephemeral must be boolean: {path}")
    return VerifiedRollout(
        path=path.resolve(),
        thread_id=ThreadId(identity),
        model=model,
        effort=effort,
        sandbox=sandbox,
        completion=terminal,
        started_at=started_at,
        completed_at=completed_at,
        ephemeral=ephemeral,
    )
