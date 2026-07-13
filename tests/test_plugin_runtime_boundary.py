from __future__ import annotations

from tests.test_plugin_runtime_cli import CopiedPluginCase


class PluginRuntimeBoundaryTests(CopiedPluginCase):
    def test_missing_provenance_module_is_redacted_at_cli_boundary(self) -> None:
        # Given: a copied plugin whose lazy runtime dependency is unavailable.
        scripts = self.plugin / "skills" / "codex-orchestrator-v2" / "scripts"
        provenance = scripts / "orchestration_provenance.py"
        hidden = scripts / "provenance.missing"
        provenance.rename(hidden)
        try:
            # When: the orchestrated CLI is launched.
            completed = self.invoke("orchestrated", self.root / "missing-provenance-output")
        finally:
            hidden.rename(provenance)

        # Then: the stdlib-only entrypoint still emits its typed redacted failure.
        self.assert_terminal_failure(completed, 70, self.root / "missing-provenance-output")
        self.assertNotIn("Traceback", completed.stderr)
