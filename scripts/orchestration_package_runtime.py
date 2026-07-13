from __future__ import annotations

import subprocess
import sys
from pathlib import Path


RUNTIME_TIMEOUT_SECONDS = 20


def _run_boundary(command: tuple[str, ...], cwd: Path) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            command,
            cwd=cwd,
            text=True,
            encoding="utf-8",
            errors="strict",
            capture_output=True,
            check=False,
            timeout=RUNTIME_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def _failure_detail(completed: subprocess.CompletedProcess[str] | None) -> str:
    if completed is None:
        return "timeout"
    lines = completed.stderr.strip().splitlines()
    return lines[-1] if lines else f"exit {completed.returncode} without diagnostics"


def validate_runtime(root: Path, plugin: Path, modules: tuple[str, ...]) -> list[str]:
    """Exercise isolated imports, config, fixtures, and CLI help with finite timeouts."""
    skill = plugin / "skills" / "codex-orchestrator-v2"
    scripts = skill / "scripts"
    fixtures = root / "tests" / "fixtures" / "orchestrated" / "canonical"
    imports = ";".join(f"import {name}" for name in modules)
    import_command = (
        sys.executable,
        "-I",
        "-B",
        "-c",
        f"import sys;sys.path.insert(0,sys.argv[1]);{imports}",
        str(scripts),
    )
    imported = _run_boundary(import_command, root)
    if imported is None or imported.returncode != 0:
        return [f"package.runtime.import_failed: {_failure_detail(imported)}"]
    config_code = (
        "import sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);"
        "from orchestration_config import load_role_catalog;load_role_catalog(Path(sys.argv[2]))"
    )
    configured = _run_boundary(
        (sys.executable, "-I", "-B", "-c", config_code, str(scripts), str(root)), root
    )
    if configured is None or configured.returncode != 0:
        return [f"package.config.invalid: {_failure_detail(configured)}"]
    fixture_code = (
        "import sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);"
        "from orchestration_contract_models import Stage,ReviewerResult;"
        "from orchestration_contracts import parse_payload,FinalContext;"
        "p=Path(sys.argv[2]);r=parse_payload((p/'reviewer_result.json').read_text(encoding='utf-8'),Stage.REVIEWER_RESULT);"
        "ctx=FinalContext(r) if isinstance(r,ReviewerResult) else None;"
        "[parse_payload((p/f'{s.value}.json').read_text(encoding='utf-8'),s,ctx if s is Stage.FINAL_REPORT else None) for s in Stage]"
    )
    fixtures_result = _run_boundary(
        (sys.executable, "-I", "-B", "-c", fixture_code, str(scripts), str(fixtures)), root
    )
    if fixtures_result is None or fixtures_result.returncode != 0:
        return [f"package.fixture.invalid: {_failure_detail(fixtures_result)}"]
    help_result = _run_boundary(
        (sys.executable, "-I", "-B", str(scripts / "run_orchestration.py"), "--help"), root
    )
    if help_result is None or help_result.returncode != 0 or "--route" not in help_result.stdout:
        return ["package.runtime.help_failed: copied entrypoint did not expose CLI help"]
    return []
