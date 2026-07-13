from __future__ import annotations

import hashlib
import json
import os
import stat
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, Final

from _runtime_paths import (
    RuntimeContractError,
    entry_exists,
    is_within,
    safe_existing_directory,
    safe_external_session_root,
    safe_regular_file,
)


MAX_PERSISTED_ROLLOUT_BYTES: Final[int] = 8 * 1024 * 1024
MAX_PERSISTED_ROLLOUT_LINE_BYTES: Final[int] = 1024 * 1024
MAX_PERSISTED_ROLLOUT_RECORDS: Final[int] = 4096


@dataclass(frozen=True, slots=True)
class FileIdentity:
    """Stable operating-system identity for one evidence file."""

    device: int
    inode: int


@dataclass(frozen=True, slots=True)
class ContentDigest:
    """Bounded content facts captured from one rollout file read."""

    byte_count: int
    sha256: str


@dataclass(frozen=True, slots=True)
class RolloutSnapshot:
    """Stable identity and content facts used to detect evidence rewrites."""

    identity: FileIdentity
    size: int
    digest: ContentDigest


def _file_identity(status: os.stat_result) -> FileIdentity:
    """Capture operating-system fields that detect an atomic replacement."""
    if not stat.S_ISREG(status.st_mode):
        raise RuntimeContractError("Persisted rollout is not a regular file.")
    return FileIdentity(device=status.st_dev, inode=status.st_ino)


def _bounded_digest(stream: BinaryIO) -> ContentDigest:
    """Hash one bounded rollout stream without parsing its records."""
    hasher = hashlib.sha256()
    total_bytes = 0
    while True:
        chunk = stream.read(64 * 1024)
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > MAX_PERSISTED_ROLLOUT_BYTES:
            raise RuntimeContractError("Persisted rollout exceeds the total byte limit.")
        hasher.update(chunk)
    return ContentDigest(byte_count=total_bytes, sha256=hasher.hexdigest())


def _safe_session_file(path: Path, session_root: Path) -> Path:
    """Require an evidence file to remain a regular child of its safe session root."""
    root = safe_existing_directory(session_root, "Codex session root")
    candidate = safe_regular_file(path, "Persisted rollout")
    if not is_within(root, candidate):
        raise RuntimeContractError(f"Persisted rollout escapes the Codex session root: {candidate}")
    return candidate


def session_jsonl_files(
    session_root: Path,
    workspace: Path,
    *,
    tolerate_unreadable_files: bool = False,
) -> frozenset[Path]:
    """List rollout candidates, normally requiring each entry to be safe first."""
    if not entry_exists(session_root):
        raise RuntimeContractError(f"Codex session root directory is missing: {session_root}")
    root = safe_external_session_root(workspace, session_root)
    candidates: set[Path] = set()
    for current, directory_names, file_names in os.walk(root, followlinks=False):
        current_path = safe_existing_directory(Path(current), "Codex session directory")
        for name in directory_names:
            safe_existing_directory(current_path / name, "Codex session directory")
        for name in file_names:
            candidate = current_path / name
            if candidate.suffix == ".jsonl":
                try:
                    candidates.add(_safe_session_file(candidate, root))
                except RuntimeContractError:
                    if not tolerate_unreadable_files:
                        raise
                    candidates.add(candidate)
    return frozenset(candidates)


def parse_rollout_timestamp(value: object, label: str) -> datetime:
    """Parse one required, timezone-aware persisted rollout timestamp."""
    if not isinstance(value, str) or not value.strip():
        raise RuntimeContractError(f"Persisted rollout {label} timestamp is missing.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise RuntimeContractError(f"Persisted rollout {label} timestamp is invalid.") from error
    if parsed.tzinfo is None:
        raise RuntimeContractError(f"Persisted rollout {label} timestamp must include a timezone.")
    return parsed


def _add_record(
    line: bytes,
    records: list[dict[str, object]],
    previous_timestamp: datetime | None,
) -> datetime | None:
    """Strictly decode, parse, and time-order one nonblank JSONL record."""
    if line.endswith(b"\r"):
        line = line[:-1]
    if not line:
        return previous_timestamp
    if len(records) >= MAX_PERSISTED_ROLLOUT_RECORDS:
        raise RuntimeContractError("Persisted rollout exceeds the record limit.")
    try:
        text = line.decode("utf-8", errors="strict")
    except UnicodeDecodeError as error:
        raise RuntimeContractError("Persisted rollout contains invalid UTF-8.") from error
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as error:
        raise RuntimeContractError("Persisted rollout JSON is malformed.") from error
    if type(raw) is not dict or not isinstance(raw.get("type"), str):
        raise RuntimeContractError("Persisted rollout record is malformed.")
    timestamp = parse_rollout_timestamp(raw.get("timestamp"), "record")
    if previous_timestamp is not None and timestamp < previous_timestamp:
        raise RuntimeContractError("Persisted rollout timestamps are out of order.")
    records.append(raw)
    return timestamp


def _read_jsonl(stream: BinaryIO) -> tuple[tuple[dict[str, object], ...], ContentDigest]:
    """Read one rollout with the PowerShell controller's hard size limits."""
    hasher = hashlib.sha256()
    records: list[dict[str, object]] = []
    line = bytearray()
    previous_timestamp: datetime | None = None
    total_bytes = 0
    while True:
        chunk = stream.read(64 * 1024)
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > MAX_PERSISTED_ROLLOUT_BYTES:
            raise RuntimeContractError("Persisted rollout exceeds the total byte limit.")
        hasher.update(chunk)
        for value in chunk:
            if value == 10:
                previous_timestamp = _add_record(bytes(line), records, previous_timestamp)
                line.clear()
                continue
            if len(line) >= MAX_PERSISTED_ROLLOUT_LINE_BYTES:
                raise RuntimeContractError("Persisted rollout line exceeds the byte limit.")
            line.append(value)
    if line:
        _add_record(bytes(line), records, previous_timestamp)
    if not records:
        raise RuntimeContractError("Persisted rollout contains no JSON records.")
    return tuple(records), ContentDigest(byte_count=total_bytes, sha256=hasher.hexdigest())


def _pre_read_snapshot(safe_path: Path, session_root: Path) -> RolloutSnapshot:
    """Capture bounded rollout content facts before the validation read opens it."""
    try:
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(safe_path, flags)
    except OSError as error:
        raise RuntimeContractError(f"Persisted rollout could not be opened safely: {safe_path}") from error
    try:
        initial_status = os.fstat(descriptor)
        identity = _file_identity(initial_status)
        if _file_identity(_safe_session_file(safe_path, session_root).lstat()) != identity:
            raise RuntimeContractError("Persisted rollout file identity changed before pre-read.")
        if initial_status.st_size > MAX_PERSISTED_ROLLOUT_BYTES:
            raise RuntimeContractError("Persisted rollout exceeds the total byte limit.")
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            digest = _bounded_digest(stream)
        after_read = os.fstat(descriptor)
        after_path = _safe_session_file(safe_path, session_root).lstat()
        if _file_identity(after_read) != identity or _file_identity(after_path) != identity:
            raise RuntimeContractError("Persisted rollout file identity changed during pre-read.")
        if after_read.st_size != initial_status.st_size or digest.byte_count != initial_status.st_size:
            raise RuntimeContractError("Persisted rollout size changed during pre-read.")
        return RolloutSnapshot(identity=identity, size=initial_status.st_size, digest=digest)
    except OSError as error:
        raise RuntimeContractError(f"Persisted rollout could not be pre-read safely: {safe_path}") from error
    finally:
        os.close(descriptor)


def read_rollout_records(path: Path, session_root: Path) -> tuple[dict[str, object], ...]:
    """Read one safe rollout while proving its path and file identity stay stable."""
    safe_path = _safe_session_file(path, session_root)
    snapshot = _pre_read_snapshot(safe_path, session_root)
    try:
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(safe_path, flags)
    except OSError as error:
        raise RuntimeContractError(f"Persisted rollout could not be opened safely: {safe_path}") from error
    try:
        opened = _file_identity(os.fstat(descriptor))
        before_path = _safe_session_file(safe_path, session_root).lstat()
        if (
            opened != snapshot.identity
            or _file_identity(before_path) != snapshot.identity
            or before_path.st_size != snapshot.size
        ):
            raise RuntimeContractError("Persisted rollout file identity changed before validation.")
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            records, digest = _read_jsonl(stream)
        after_read = os.fstat(descriptor)
        after_path = _safe_session_file(safe_path, session_root).lstat()
        if (
            _file_identity(after_read) != snapshot.identity
            or _file_identity(after_path) != snapshot.identity
            or after_read.st_size != snapshot.size
            or after_path.st_size != snapshot.size
            or digest.byte_count != snapshot.size
        ):
            raise RuntimeContractError("Persisted rollout file identity changed during validation.")
        if digest != snapshot.digest:
            raise RuntimeContractError("Persisted rollout content changed during validation.")
        return records
    except OSError as error:
        raise RuntimeContractError(f"Persisted rollout could not be validated safely: {safe_path}") from error
    finally:
        os.close(descriptor)
