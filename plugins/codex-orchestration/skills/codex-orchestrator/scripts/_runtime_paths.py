from __future__ import annotations

import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class RuntimeContractError(Exception):
    """A fail-closed violation of the packaged runtime contract."""

    message: str

    def __str__(self) -> str:
        return self.message


@dataclass(frozen=True, slots=True)
class ArtifactPaths:
    """Fresh controller-owned aggregate artifact paths for one route."""

    output_directory: Path
    events: Path
    diagnostics: Path
    final: Path
    dispatches: Path
    route_summary: Path


def absolute_path(path: Path) -> Path:
    """Return a lexical absolute path without resolving possible links."""
    return Path(os.path.abspath(os.fspath(path)))


def _has_parent_traversal(path: Path) -> bool:
    return ".." in path.parts


def _entry_stat(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def entry_exists(path: Path) -> bool:
    """Detect a path entry, including dangling links."""
    return _entry_stat(path) is not None


def _is_reparse_or_link(status: os.stat_result) -> bool:
    attributes = getattr(status, "st_file_attributes", 0)
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return stat.S_ISLNK(status.st_mode) or bool(attributes & reparse)


def assert_no_reparse_ancestor(path: Path, label: str) -> None:
    """Reject links and Windows reparse points in every existing ancestor."""
    current = absolute_path(path)
    chain: list[Path] = []
    while True:
        chain.append(current)
        if current.parent == current:
            break
        current = current.parent
    for candidate in reversed(chain):
        status = _entry_stat(candidate)
        if status is not None and _is_reparse_or_link(status):
            raise RuntimeContractError(f"{label} may not use a link or reparse point: {candidate}")


def safe_existing_directory(path: Path, label: str) -> Path:
    """Return an existing ordinary directory after link/reparse validation."""
    if _has_parent_traversal(path):
        raise RuntimeContractError(f"{label} path may not contain parent traversal: {path}")
    candidate = absolute_path(path)
    status = _entry_stat(candidate)
    if status is None or not stat.S_ISDIR(status.st_mode):
        raise RuntimeContractError(f"{label} directory is missing or not a directory: {candidate}")
    assert_no_reparse_ancestor(candidate, label)
    return candidate


def safe_regular_file(path: Path, label: str) -> Path:
    """Return an existing ordinary file after link/reparse validation."""
    if _has_parent_traversal(path):
        raise RuntimeContractError(f"{label} path may not contain parent traversal: {path}")
    candidate = absolute_path(path)
    status = _entry_stat(candidate)
    if status is None or not stat.S_ISREG(status.st_mode):
        raise RuntimeContractError(f"{label} file is missing or not a regular file: {candidate}")
    assert_no_reparse_ancestor(candidate, label)
    return candidate


def is_within(root: Path, candidate: Path) -> bool:
    """Compare lexical paths without following links, case-insensitively on Windows."""
    root_text = os.path.normcase(os.fspath(absolute_path(root)))
    candidate_text = os.path.normcase(os.fspath(absolute_path(candidate)))
    try:
        return os.path.commonpath((root_text, candidate_text)) == root_text
    except ValueError:
        return False


def _paths_are_disjoint(first: Path, second: Path) -> bool:
    return not is_within(first, second) and not is_within(second, first)


def _physical_existing_path(path: Path, label: str) -> Path:
    """Return the physical form of an already-safe existing path."""
    try:
        return absolute_path(path.resolve(strict=True))
    except OSError as error:
        raise RuntimeContractError(f"{label} physical path could not be resolved: {path}") from error


def _physical_controller_cwd(controller_cwd: Path) -> Path:
    """Return the validated physical controller CWD, including a junction target."""
    try:
        status = controller_cwd.lstat()
    except OSError as error:
        raise RuntimeContractError(
            f"Controller current directory could not be inspected: {controller_cwd}"
        ) from error
    if not stat.S_ISDIR(status.st_mode):
        raise RuntimeContractError(
            f"Controller current directory is missing or not a directory: {controller_cwd}"
        )
    physical = _physical_existing_path(controller_cwd, "Controller current directory")
    return safe_existing_directory(physical, "Controller current directory physical path")


def _codex_executable_names() -> tuple[str, ...]:
    if os.name != "nt":
        return ("codex",)
    extensions = tuple(
        extension.strip()
        for extension in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";")
        if extension.strip().startswith(".")
    )
    return tuple(f"codex{extension}" for extension in extensions)


def trusted_codex_executable(workspace: Path) -> Path:
    """Resolve one absolute, external ordinary Codex executable from PATH only."""
    safe_workspace = safe_existing_directory(workspace, "Workspace")
    physical_workspace = _physical_existing_path(safe_workspace, "Workspace")
    try:
        controller_cwd = absolute_path(Path.cwd())
    except OSError as error:
        raise RuntimeContractError("Controller current directory could not be resolved.") from error
    physical_controller_cwd = _physical_controller_cwd(controller_cwd)
    for directory_text in os.environ.get("PATH", "").split(os.pathsep):
        if not directory_text:
            continue
        directory = absolute_path(Path(directory_text))
        if is_within(controller_cwd, directory):
            continue
        for executable_name in _codex_executable_names():
            candidate = directory / executable_name
            try:
                safe_candidate = safe_regular_file(candidate, "Codex executable")
            except RuntimeContractError:
                continue
            if os.name != "nt" and not os.access(safe_candidate, os.X_OK):
                continue
            physical_candidate = _physical_existing_path(safe_candidate, "Codex executable")
            if is_within(physical_controller_cwd, physical_candidate):
                continue
            if is_within(safe_workspace, safe_candidate) or is_within(
                physical_workspace, physical_candidate
            ):
                continue
            return safe_candidate
    raise RuntimeContractError(
        "No trusted Codex executable is available outside the workspace and controller current directory."
    )


def safe_external_session_root(workspace: Path, session_root: Path) -> Path:
    """Require Codex evidence storage to be a safe directory external to the worker workspace."""
    safe_workspace = safe_existing_directory(workspace, "Workspace")
    safe_session_root = safe_existing_directory(session_root, "Codex session root")
    if not _paths_are_disjoint(safe_workspace, safe_session_root):
        raise RuntimeContractError(
            "Codex session root must be external to and not contain the workspace."
        )
    physical_workspace = _physical_existing_path(safe_workspace, "Workspace")
    physical_session_root = _physical_existing_path(safe_session_root, "Codex session root")
    if not _paths_are_disjoint(physical_workspace, physical_session_root):
        raise RuntimeContractError(
            "Codex session root physical path must be external to and not contain the workspace."
        )
    return safe_session_root


def fresh_external_artifact_root(workspace: Path, output_directory: Path) -> Path:
    """Create one fresh artifact root outside the untrusted worker workspace."""
    if _has_parent_traversal(output_directory):
        raise RuntimeContractError(
            f"Controller artifact directory may not contain parent traversal: {output_directory}"
        )
    safe_workspace = safe_existing_directory(workspace, "Workspace")
    candidate = absolute_path(output_directory)
    if is_within(safe_workspace, candidate) or is_within(candidate, safe_workspace):
        raise RuntimeContractError(
            "Controller artifact directory must be external to and not contain the workspace."
        )
    assert_no_reparse_ancestor(candidate, "Controller artifact directory")
    if entry_exists(candidate):
        raise RuntimeContractError(f"Controller artifact directory must be fresh: {candidate}")
    parent = safe_existing_directory(candidate.parent, "Controller artifact parent")
    physical_workspace = _physical_existing_path(safe_workspace, "Workspace")
    physical_candidate = _physical_existing_path(parent, "Controller artifact parent") / candidate.name
    if not _paths_are_disjoint(physical_workspace, physical_candidate):
        raise RuntimeContractError(
            "Controller artifact directory physical path must be external to and not contain the workspace."
        )
    try:
        candidate.mkdir()
    except FileExistsError as error:
        raise RuntimeContractError(f"Controller artifact directory must be fresh: {candidate}") from error
    if candidate.parent != parent:
        raise RuntimeContractError("Controller artifact parent changed during creation.")
    safe_candidate = safe_existing_directory(candidate, "Controller artifact")
    if not _paths_are_disjoint(
        physical_workspace, _physical_existing_path(safe_candidate, "Controller artifact")
    ):
        raise RuntimeContractError(
            "Controller artifact directory physical path must be external to and not contain the workspace."
        )
    return safe_candidate


def fresh_child_directory(root: Path, name: str, label: str) -> Path:
    """Create a fresh, contained controller artifact child directory."""
    if Path(name).name != name or _has_parent_traversal(Path(name)):
        raise RuntimeContractError(f"{label} name must be a single safe path component: {name}")
    safe_root = safe_existing_directory(root, "Controller artifact")
    candidate = safe_root / name
    if not is_within(safe_root, candidate) or entry_exists(candidate):
        raise RuntimeContractError(f"{label} directory must be fresh and contained: {candidate}")
    try:
        candidate.mkdir()
    except FileExistsError as error:
        raise RuntimeContractError(f"{label} directory must be fresh: {candidate}") from error
    return safe_existing_directory(candidate, label)


def fresh_artifact_file(root: Path, name: str, label: str) -> Path:
    """Create an empty regular artifact file without permitting path escape."""
    if Path(name).name != name or _has_parent_traversal(Path(name)):
        raise RuntimeContractError(f"{label} name must be a single safe path component: {name}")
    safe_root = safe_existing_directory(root, "Controller artifact")
    candidate = safe_root / name
    if not is_within(safe_root, candidate) or entry_exists(candidate):
        raise RuntimeContractError(f"{label} artifact must be fresh and contained: {candidate}")
    try:
        with candidate.open("x", encoding="utf-8"):
            pass
    except FileExistsError as error:
        raise RuntimeContractError(f"{label} artifact must be fresh: {candidate}") from error
    return safe_regular_file(candidate, label)


def read_safe_text(path: Path, label: str) -> str:
    """Read a regular artifact only after rechecking its path boundary."""
    return safe_regular_file(path, label).read_text(encoding="utf-8")


def write_safe_text(path: Path, label: str, text: str) -> None:
    """Rewrite a regular controller artifact only after rechecking its boundary."""
    safe_path = safe_regular_file(path, label)
    with safe_path.open("w", encoding="utf-8", newline="\n") as file:
        file.write(text)
    safe_regular_file(safe_path, label)


def initialize_artifacts(workspace: Path, output_directory: Path) -> ArtifactPaths:
    """Allocate the complete aggregate artifact set before any role dispatch."""
    root = fresh_external_artifact_root(workspace, output_directory)
    return artifact_paths(root)


def artifact_paths(root: Path) -> ArtifactPaths:
    """Allocate aggregate artifact files inside one validated controller root."""
    safe_root = safe_existing_directory(root, "Controller artifact")
    return ArtifactPaths(
        output_directory=safe_root,
        events=fresh_artifact_file(safe_root, "events.jsonl", "Events"),
        diagnostics=fresh_artifact_file(safe_root, "diagnostics.log", "Diagnostics"),
        final=fresh_artifact_file(safe_root, "final.txt", "Final response"),
        dispatches=fresh_artifact_file(safe_root, "dispatches.jsonl", "Dispatches"),
        route_summary=fresh_artifact_file(safe_root, "route-summary.json", "Route summary"),
    )


def _failure_parent_candidates() -> tuple[Path, ...]:
    """Return only platform-owned parent directories for fresh failure roots."""
    temporary = Path(tempfile.gettempdir())
    filesystem_root = temporary
    while filesystem_root.parent != filesystem_root:
        filesystem_root = filesystem_root.parent
    candidates = [temporary]
    if os.name == "nt":
        public = os.environ.get("PUBLIC")
        if public:
            candidates.append(Path(public))
    else:
        candidates.append(Path("/var/tmp"))
    candidates.extend((Path.home(), filesystem_root))
    unique: list[Path] = []
    for candidate in candidates:
        if candidate not in unique:
            unique.append(candidate)
    return tuple(unique)


def failure_artifacts(workspace_hint: Path, output_hint: Path) -> ArtifactPaths:
    """Allocate safe failure artifacts when normal input validation cannot proceed.

    The root is atomically allocated by the platform temporary-directory API;
    it never derives from, reuses, or writes through a caller-provided path.
    """
    workspace = absolute_path(workspace_hint)
    output = absolute_path(output_hint)
    for candidate_parent in _failure_parent_candidates():
        try:
            safe_parent = safe_existing_directory(
                Path(candidate_parent), "System failure artifact parent"
            )
            if not _paths_are_disjoint(safe_parent, workspace) or not _paths_are_disjoint(
                safe_parent, output
            ):
                continue
            root = Path(
                tempfile.mkdtemp(prefix="codex-orchestration-failure-", dir=os.fspath(safe_parent))
            )
            safe_root = safe_existing_directory(root, "Failure controller artifact")
        except RuntimeContractError:
            continue
        except OSError:
            continue
        if not _paths_are_disjoint(safe_root, workspace) or not _paths_are_disjoint(
            safe_root, output
        ):
            safe_root.rmdir()
            continue
        return artifact_paths(safe_root)
    raise RuntimeContractError(
        "Could not allocate a safe external controller failure artifact directory; no artifact was written."
    )
