"""Resolve Windows Codex launchers to data-only native argv."""

from __future__ import annotations

import os
import shlex
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from orchestration_session_types import CodexExecutable


NATIVE_SUFFIXES: Final = frozenset({".com", ".exe"})
SHELL_HOSTS: Final = frozenset(
    {
        "cmd",
        "cmd.exe",
        "command",
        "command.com",
        "powershell",
        "powershell.exe",
        "powershell_ise",
        "powershell_ise.exe",
        "pwsh",
        "pwsh.exe",
    }
)


@dataclass(frozen=True, slots=True)
class ExecutableResolutionError(Exception):
    launcher: Path
    reason: str

    def __str__(self) -> str:
        return f"cannot resolve Codex launcher {self.launcher}: {self.reason}"


def resolve_codex_executable() -> CodexExecutable:
    """Resolve Codex without placing user arguments in a command interpreter string."""
    resolved = shutil.which("codex") or "codex"
    launcher = Path(resolved)
    if os.name != "nt":
        return CodexExecutable(resolved, ())
    if launcher.suffix.lower() not in {".bat", ".cmd"}:
        return CodexExecutable(_native_transport(resolved, launcher), ())
    sibling = launcher.with_suffix(".exe")
    if sibling.is_file():
        return CodexExecutable(_native_transport(str(sibling), launcher), ())
    npm = _npm_launcher(launcher)
    if npm is not None:
        return npm
    try:
        return _simple_launcher(launcher)
    except ExecutableResolutionError:
        native = shutil.which("codex.exe")
        if native is not None:
            return CodexExecutable(_native_transport(native, launcher), ())
        raise


def _npm_launcher(launcher: Path) -> CodexExecutable | None:
    script = launcher.parent / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
    if not script.is_file():
        return None
    sibling = launcher.parent / "node.exe"
    node = str(sibling) if sibling.is_file() else shutil.which("node.exe") or shutil.which("node")
    if node is None:
        raise ExecutableResolutionError(launcher, "the npm launcher requires node")
    return CodexExecutable(_native_transport(node, launcher), (str(script),))


def _simple_launcher(launcher: Path) -> CodexExecutable:
    try:
        lines = tuple(
            line.strip()
            for line in launcher.read_text(encoding="utf-8-sig").splitlines()
            if line.strip()
        )
    except (OSError, UnicodeError) as error:
        raise ExecutableResolutionError(launcher, "launcher is unreadable") from error
    if len(lines) != 1 or not lines[0].endswith("%*"):
        raise ExecutableResolutionError(launcher, "unsupported batch launcher shape")
    command = lines[0][:-2].strip().removeprefix("@").strip()
    tokens = tuple(
        token[1:-1]
        if len(token) >= 2 and token.startswith('"') and token.endswith('"')
        else token
        for token in shlex.split(command, posix=False)
    )
    if not tokens or not tokens[0]:
        raise ExecutableResolutionError(launcher, "batch launcher has no executable")
    executable = _native_transport(tokens[0], launcher)
    return CodexExecutable(executable, tokens[1:])


def _native_transport(command: str, launcher: Path) -> str:
    resolved = shutil.which(command)
    candidate = Path(resolved if resolved is not None else command)
    try:
        canonical = candidate.resolve(strict=True)
    except OSError as error:
        raise ExecutableResolutionError(
            launcher,
            "launcher transport is not an available native executable",
        ) from error
    name = canonical.name.casefold()
    if name in SHELL_HOSTS:
        raise ExecutableResolutionError(launcher, "launcher transport is a command interpreter")
    if canonical.suffix.casefold() not in NATIVE_SUFFIXES:
        raise ExecutableResolutionError(
            launcher,
            "launcher transport is not a native executable",
        )
    return str(canonical)
