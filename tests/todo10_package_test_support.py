from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def copy_validation_repository(destination: Path) -> Path:
    """Copy only repository surfaces owned by the package validator."""
    for relative in (
        Path(".codex"),
        Path(".agents") / "skills" / "codex-orchestrator-v2",
        Path("plugins") / "codex-orchestration-v2",
        Path("tests") / "fixtures" / "orchestrated",
    ):
        source = ROOT / relative
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, target)
    return destination


def run_validator(root: Path) -> subprocess.CompletedProcess[str]:
    """Run the repository validator against a copied contract with a finite timeout."""
    return subprocess.run(
        (sys.executable, str(ROOT / "scripts" / "validate_orchestration.py"), "--root", str(root), "--scope", "all"),
        cwd=root,
        text=True,
        encoding="utf-8",
        errors="strict",
        capture_output=True,
        check=False,
        timeout=30,
    )
