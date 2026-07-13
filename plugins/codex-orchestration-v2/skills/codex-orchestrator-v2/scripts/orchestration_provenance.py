"""Controller-owned artifact envelopes and tamper-evident ledger."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Final, Mapping, NewType

from orchestration_contract_models import JsonValue
from orchestration_run_directory import exclusive_file


ArtifactHash = NewType("ArtifactHash", str)
ROUTE_VERSION = "orchestrated-v1"
EXPECTED_ATTEMPT_BY_STAGE: Final[Mapping[str, int]] = MappingProxyType({
    "initial_plan": 1,
    "research": 1,
    "implementation_plan": 1,
    "worker_attempt_1": 1,
    "reviewer_attempt_1": 1,
    "worker_attempt_2": 2,
    "reviewer_attempt_2": 2,
    "final_report": 1,
})


@dataclass(frozen=True, slots=True)
class ProvenanceError(Exception):
    path: Path
    reason: str

    def __str__(self) -> str:
        return f"invalid provenance at {self.path}: {self.reason}"


@dataclass(frozen=True, slots=True)
class InputArtifact:
    path: str
    sha256: ArtifactHash


@dataclass(frozen=True, slots=True)
class ArtifactEnvelope:
    route_version: str
    stage: str
    attempt: int
    dispatch_id: str
    role: str
    thread_id: str
    rollout_completed_at: str
    input_artifacts: tuple[InputArtifact, ...]
    payload_sha256: ArtifactHash
    validated_payload: JsonValue


@dataclass(frozen=True, slots=True)
class StoredArtifact:
    path: Path
    relative_path: str
    sha256: ArtifactHash


def canonical_json(value: JsonValue) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def sha256_bytes(content: bytes) -> ArtifactHash:
    return ArtifactHash(hashlib.sha256(content).hexdigest())


def sha256_file(path: Path) -> ArtifactHash:
    try:
        return sha256_bytes(path.read_bytes())
    except OSError as error:
        raise ProvenanceError(path, str(error)) from error


def payload_hash(payload: JsonValue) -> ArtifactHash:
    return sha256_bytes(canonical_json(payload).encode("utf-8"))


def verify_artifacts(artifacts: tuple[StoredArtifact, ...]) -> None:
    for artifact in artifacts:
        if sha256_file(artifact.path) != artifact.sha256:
            raise ProvenanceError(artifact.path, "artifact hash changed after validation")


class ProvenanceStore:
    """Mutable append ledger; mutation is its single controller-owned purpose."""

    __slots__ = ("_artifacts", "_ledger_hash", "_manifest_hash", "root")

    def __init__(self, root: Path) -> None:
        self.root = root
        self._artifacts: tuple[StoredArtifact, ...] = ()
        self._ledger_hash: ArtifactHash | None = None
        self._manifest_hash: ArtifactHash | None = None
        exclusive_file(root / "stage-artifacts.jsonl")
        self._ledger_hash = sha256_file(root / "stage-artifacts.jsonl")

    @property
    def artifacts(self) -> tuple[StoredArtifact, ...]:
        return self._artifacts

    def verify(self) -> None:
        verify_artifacts(self._artifacts)
        self._verify_owned(self.root / "stage-artifacts.jsonl", self._ledger_hash)
        if self._manifest_hash is not None:
            self._verify_owned(self.root / "run-manifest.json", self._manifest_hash)

    def persist(self, envelope: ArtifactEnvelope, ordinal: int) -> StoredArtifact:
        if envelope.route_version != ROUTE_VERSION:
            raise ProvenanceError(self.root, f"route version must be {ROUTE_VERSION}")
        if envelope.stage not in EXPECTED_ATTEMPT_BY_STAGE:
            raise ProvenanceError(self.root, f"unknown stage {envelope.stage}")
        expected_attempt = EXPECTED_ATTEMPT_BY_STAGE[envelope.stage]
        if envelope.attempt != expected_attempt:
            raise ProvenanceError(
                self.root,
                f"stage {envelope.stage} requires attempt {expected_attempt}",
            )
        if envelope.payload_sha256 != payload_hash(envelope.validated_payload):
            raise ProvenanceError(self.root, "payload hash field does not match validated payload")
        self.verify()
        stage_directory = self.root / f"stage-{ordinal:02d}-{envelope.stage.replace('_', '-')}"
        try:
            stage_directory.mkdir()
        except FileExistsError as error:
            raise ProvenanceError(stage_directory, "stage path already exists") from error
        path = stage_directory / f"attempt-{envelope.attempt:02d}.json"
        document = asdict(envelope)
        content = canonical_json(document) + "\n"
        try:
            exclusive_file(path, content)
        except FileExistsError as error:
            raise ProvenanceError(path, "attempt artifact already exists") from error
        stored = StoredArtifact(path, path.relative_to(self.root).as_posix(), sha256_file(path))
        self._append_ledger(stored, envelope)
        self._artifacts = (*self._artifacts, stored)
        return stored

    def write_manifest(self, value: JsonValue) -> None:
        self.verify()
        self._replace_manifest(value)

    def write_terminal_manifest(self, value: JsonValue) -> None:
        """Record terminal failure after artifact tamper without trusting artifacts."""
        if self._manifest_hash is None:
            raise ProvenanceError(self.root / "run-manifest.json", "manifest was never initialized")
        self._verify_owned(self.root / "run-manifest.json", self._manifest_hash)
        self._replace_manifest(value)

    def _replace_manifest(self, value: JsonValue) -> None:
        path = self.root / "run-manifest.json"
        content = canonical_json(value) + "\n"
        if self._manifest_hash is None:
            try:
                exclusive_file(path, content)
            except FileExistsError as error:
                raise ProvenanceError(path, "stale manifest already exists") from error
        else:
            temporary = self.root / ".run-manifest.tmp"
            try:
                exclusive_file(temporary, content)
                os.replace(temporary, path)
            except OSError as error:
                temporary.unlink(missing_ok=True)
                raise ProvenanceError(path, str(error)) from error
        self._manifest_hash = sha256_file(path)

    def _append_ledger(self, artifact: StoredArtifact, envelope: ArtifactEnvelope) -> None:
        ledger = self.root / "stage-artifacts.jsonl"
        self._verify_owned(ledger, self._ledger_hash)
        record: JsonValue = {
            "artifact": artifact.relative_path,
            "artifact_sha256": artifact.sha256,
            "stage": envelope.stage,
            "attempt": envelope.attempt,
            "dispatch_id": envelope.dispatch_id,
            "inputs": [asdict(item) for item in envelope.input_artifacts],
        }
        try:
            with ledger.open("a", encoding="utf-8", newline="\n") as stream:
                stream.write(canonical_json(record) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
        except OSError as error:
            raise ProvenanceError(ledger, str(error)) from error
        self._ledger_hash = sha256_file(ledger)

    @staticmethod
    def _verify_owned(path: Path, expected: ArtifactHash | None) -> None:
        if expected is None or sha256_file(path) != expected:
            raise ProvenanceError(path, "controller-owned file changed unexpectedly")
