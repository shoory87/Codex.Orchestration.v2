"""Exclusive external run-directory safety boundary."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class RunDirectoryError(Exception):
    path: Path
    reason: str

    def __str__(self) -> str:
        return f"unsafe run directory {self.path}: {self.reason}"


def prepare_run_directory(workspace: Path, requested: Path) -> Path:
    """Claim an absent or existing-empty directory outside the workspace."""
    try:
        resolved_workspace = workspace.resolve(strict=True)
        resolved_output = requested.resolve(strict=requested.exists())
    except OSError as error:
        raise RunDirectoryError(requested, str(error)) from error
    if not resolved_workspace.is_dir():
        raise RunDirectoryError(workspace, "workspace must be a directory")
    if _inside(resolved_output, resolved_workspace):
        raise RunDirectoryError(requested, "must be outside the resolved workspace")
    _reject_reparse_chain(requested)
    try:
        if requested.exists():
            if not requested.is_dir():
                raise RunDirectoryError(requested, "destination must be a directory")
            if any(requested.iterdir()):
                raise RunDirectoryError(requested, "destination must be empty")
        else:
            requested.mkdir()
    except OSError as error:
        raise RunDirectoryError(requested, str(error)) from error
    return requested.resolve(strict=True)


def _inside(candidate: Path, workspace: Path) -> bool:
    return candidate == workspace or workspace in candidate.parents


def _reject_reparse_chain(requested: Path) -> None:
    """Reject link/reparse aliases anywhere in the requested path."""
    current = requested
    while current != current.parent:
        if current.exists():
            try:
                attributes = current.lstat().st_file_attributes
            except AttributeError:
                attributes = 0
            is_link = current.is_symlink() or bool(attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
            if is_link:
                raise RunDirectoryError(requested, "link or reparse aliases are not permitted")
        current = current.parent


def exclusive_directory(path: Path) -> Path:
    """Create a dispatch directory without accepting stale content."""
    try:
        path.mkdir()
    except FileExistsError as error:
        raise RunDirectoryError(path, "dispatch directory already exists") from error
    return path


def exclusive_file(path: Path, content: str = "") -> None:
    """Create one controller-owned UTF-8 file without replacement."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
        stream.write(content)
