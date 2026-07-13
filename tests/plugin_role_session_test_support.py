from __future__ import annotations

import os
import sys
from pathlib import Path

from tests.wrapper_test_support import WrapperTestCase


ROOT = Path(__file__).resolve().parents[1]
CODEX_STUB = ROOT / "tests" / "fixtures" / "codex_stub.py"
SESSION_MODULE = (
    ROOT
    / "plugins"
    / "codex-orchestration-v2"
    / "skills"
    / "codex-orchestrator-v2"
    / "scripts"
    / "orchestration_session.py"
)
if str(SESSION_MODULE.parent) not in sys.path:
    sys.path.insert(0, str(SESSION_MODULE.parent))

from orchestration_config import RoleName, load_role_catalog  # noqa: E402
from orchestration_session import (  # noqa: E402
    CodexExecutable,
    OutputDirectory,
    SessionRequest,
    SessionResult,
    StageContext,
    StageName,
    TaskText,
    WorkspacePath,
    invoke_role_session,
)


class PythonSessionTestCase(WrapperTestCase):
    def session_request(self, output: Path) -> SessionRequest:
        return SessionRequest(
            workspace=WorkspacePath(self.root),
            output_directory=OutputDirectory(output),
            role=load_role_catalog(self.root).get(RoleName.RUNNER),
            stage=StageName("research"),
            task=TaskText("inspect"),
            context=StageContext("P1"),
            codex_executable=CodexExecutable(sys.executable, (str(CODEX_STUB),)),
            timeout_seconds=30.0,
        )

    def session_environment(self, fault: dict[str, str]) -> dict[str, str]:
        return {
            "CODEX_HOME": str(self.codex_home),
            "CODEX_INTERNAL_ORIGINATOR_OVERRIDE": "parent-origin",
            "CODEX_THREAD_ID": "parent-thread",
            "CODEX_PERMISSION_PROFILE": "parent-profile",
            **fault,
        }

    @staticmethod
    def invoke(request: SessionRequest) -> SessionResult:
        return invoke_role_session(request)
