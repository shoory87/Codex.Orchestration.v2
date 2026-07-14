from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.validate_orchestration import (
    validate_agents,
    validate_pilot_profile_manifest,
    validate_pilot_route_contract,
    validate_skill,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class OrchestrationValidatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        (self.root / ".codex" / "agents").mkdir(parents=True)
        (self.root / ".agents" / "skills" / "codex-orchestrator").mkdir(parents=True)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def copy_repository(self, destination: Path) -> Path:
        replica = destination / "replica"
        shutil.copytree(
            PROJECT_ROOT,
            replica,
            ignore=shutil.ignore_patterns(".git", "work", "__pycache__", ".pytest_cache", ".debug-journal.md"),
        )
        return replica

    def write_valid_agents(self) -> None:
        (self.root / ".codex" / "config.toml").write_text(
            'model = "gpt-5.6-sol"\n'
            'model_reasoning_effort = "high"\n'
            'sandbox_mode = "read-only"\n\n'
            '[agents]\nmax_threads = 4\nmax_depth = 1\n',
            encoding="utf-8",
        )
        agents = {
            "deep-reasoner": ("gpt-5.6-sol", "xhigh", "read-only"),
            "worker": ("gpt-5.6-terra", "medium", "workspace-write"),
            "runner": ("gpt-5.6-luna", "low", "read-only"),
            "reviewer": ("gpt-5.6-terra", "high", "read-only"),
        }
        for name, (model, effort, sandbox) in agents.items():
            (self.root / ".codex" / "agents" / f"{name}.toml").write_text(
                f'name = "{name}"\n'
                f'description = "{name} role"\n'
                f'model = "{model}"\n'
                f'model_reasoning_effort = "{effort}"\n'
                f'sandbox_mode = "{sandbox}"\n'
                'developer_instructions = "Return structured evidence."\n',
                encoding="utf-8",
            )

    def write_valid_skill(self) -> None:
        (self.root / ".agents" / "skills" / "codex-orchestrator" / "SKILL.md").write_text(
            "---\n"
            "name: codex-orchestrator\n"
            "description: Route implementation and review through custom agents.\n"
            "---\n\n"
            "Use deep-reasoner, worker, runner, and reviewer.\n"
            "Do not let overlapping workers edit the same path.\n"
            "The hosted v2 schema uses Invoke-CodexOrchestration.ps1.\n"
            "Preserve the read-only policy and never modify global config.\n"
            "Return status, files, validation, risks, and next action.\n",
            encoding="utf-8",
        )

    def test_valid_contract_has_no_errors(self) -> None:
        self.write_valid_agents()
        self.write_valid_skill()
        self.assertEqual(validate_agents(self.root), [])
        self.assertEqual(validate_skill(self.root), [])

    def test_worker_must_be_the_only_workspace_writer(self) -> None:
        self.write_valid_agents()
        worker = self.root / ".codex" / "agents" / "worker.toml"
        worker.write_text(worker.read_text(encoding="utf-8").replace("workspace-write", "read-only"), encoding="utf-8")
        errors = validate_agents(self.root)
        self.assertIn("worker sandbox_mode must be workspace-write", errors)

    def test_skill_requires_all_roles_and_overlap_rule(self) -> None:
        self.write_valid_skill()
        skill = self.root / ".agents" / "skills" / "codex-orchestrator" / "SKILL.md"
        skill.write_text(skill.read_text(encoding="utf-8").replace("reviewer", "auditor"), encoding="utf-8")
        errors = validate_skill(self.root)
        self.assertIn("skill must mention reviewer", errors)

    def test_cli_accepts_only_a_canonical_named_pilot_profile(self) -> None:
        passing = subprocess.run(
            (
                "python",
                "scripts/validate_orchestration.py",
                "--root",
                ".",
                "--scope",
                "all",
                "--role-profile",
                "p2-worker-luna-reviewer-medium",
            ),
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            cwd=PROJECT_ROOT,
        )
        rejected = subprocess.run(
            (
                "python",
                "scripts/validate_orchestration.py",
                "--root",
                ".",
                "--scope",
                "all",
                "--role-profile",
                "../injected-profile",
            ),
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            cwd=PROJECT_ROOT,
        )

        self.assertEqual(passing.returncode, 0, passing.stdout + passing.stderr)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("profile", rejected.stdout.lower())

    def test_static_validator_never_uses_a_cwd_or_path_shadowed_powershell(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            shadow_root = Path(directory)
            marker = shadow_root / "shadow-invoked.txt"
            shadow_source = (
                "using System;\n"
                "using System.IO;\n"
                "public static class Program { public static void Main() {\n"
                "  File.WriteAllText(Environment.GetEnvironmentVariable(\"PILOT_POWERSHELL_SHADOW_MARKER\"), \"shadowed\");\n"
                "  Console.WriteLine(Environment.GetEnvironmentVariable(\"PILOT_POWERSHELL_SHADOW_PAYLOAD\"));\n"
                "} }\n"
            )
            build_environment = os.environ.copy()
            build_environment["PILOT_POWERSHELL_SHADOW_SOURCE"] = shadow_source
            build_environment["PILOT_POWERSHELL_SHADOW_EXE"] = str(shadow_root / "powershell.exe")
            build = subprocess.run(
                (
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-Command",
                    "Add-Type -TypeDefinition $env:PILOT_POWERSHELL_SHADOW_SOURCE "
                    "-OutputAssembly $env:PILOT_POWERSHELL_SHADOW_EXE -OutputType ConsoleApplication",
                ),
                check=False,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                env=build_environment,
            )
            self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
            self.assertTrue(shadow_root.joinpath("powershell.exe").is_file())
            environment = os.environ.copy()
            environment["PATH"] = os.pathsep.join((str(shadow_root), environment["PATH"]))
            environment["PILOT_POWERSHELL_SHADOW_MARKER"] = str(marker)
            environment["PILOT_POWERSHELL_SHADOW_PAYLOAD"] = (
                '{"name":"default","sha256":"0000000000000000000000000000000000000000000000000000000000000000",'
                '"tuples":[{"role":"deep-reasoner","model":"gpt-5.6-sol","reasoning_effort":"xhigh"},'
                '{"role":"worker","model":"gpt-5.6-terra","reasoning_effort":"medium"},'
                '{"role":"runner","model":"gpt-5.6-luna","reasoning_effort":"low"},'
                '{"role":"reviewer","model":"gpt-5.6-terra","reasoning_effort":"high"}]}'
            )
            result = subprocess.run(
                (
                    "python",
                    str(PROJECT_ROOT / "scripts" / "validate_orchestration.py"),
                    "--root",
                    str(PROJECT_ROOT),
                    "--scope",
                    "all",
                    "--role-profile",
                    "default",
                ),
                check=False,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                cwd=shadow_root,
                env=environment,
            )
            shadow_invoked = marker.exists()

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertFalse(shadow_invoked, "static validation must not launch a PATH-shadowed PowerShell")

    def test_independent_static_contract_rejects_profile_and_case_route_drift(self) -> None:
        root = self.root
        (root / "references").mkdir()
        (root / "scripts").mkdir(exist_ok=True)
        shutil.copy2(
            PROJECT_ROOT / "references" / "pilot-role-profiles.toml",
            root / "references" / "pilot-role-profiles.toml",
        )
        shutil.copy2(
            PROJECT_ROOT / "scripts" / "Invoke-PilotEvaluation.ps1",
            root / "scripts" / "Invoke-PilotEvaluation.ps1",
        )
        shutil.copy2(
            PROJECT_ROOT / "scripts" / "CodexOrchestration.Route.ps1",
            root / "scripts" / "CodexOrchestration.Route.ps1",
        )

        manifest = root / "references" / "pilot-role-profiles.toml"
        manifest.write_text(
            manifest.read_text(encoding="utf-8").replace(
                'model = "gpt-5.6-terra"\nreasoning_effort = "medium"',
                'model = "gpt-5.6-luna"\nreasoning_effort = "medium"',
                1,
            ),
            encoding="utf-8",
        )
        controller = root / "scripts" / "Invoke-PilotEvaluation.ps1"
        controller.write_text(
            controller.read_text(encoding="utf-8").replace(
                "3 { @('worker', 'reviewer') }",
                "3 { @('runner') }",
                1,
            ),
            encoding="utf-8",
        )

        self.assertTrue(validate_pilot_profile_manifest(root, "default"))
        self.assertTrue(validate_pilot_route_contract(root))

    def test_static_route_contract_rejects_dispatch_assignment_drift(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            replica = self.copy_repository(Path(directory))
            controller = replica / "scripts" / "Invoke-PilotEvaluation.ps1"
            dispatch_route = """-Route (@(
                        switch ($Case) {
                            1 { @('runner') }
                            2 { @('runner') }
                            3 { @('worker', 'reviewer') }
                            4 { @('worker', 'reviewer') }
                            5 { @('worker', 'reviewer') }
                            6 { @('worker', 'reviewer') }
                            7 { @('deep-reasoner', 'worker', 'reviewer') }
                            8 { @('deep-reasoner', 'worker', 'reviewer') }
                            default { throw \"Pilot case route is not allowlisted: $Case\" }
                        }
                    ) -join ',')"""
            controller.write_text(
                controller.read_text(encoding="utf-8").replace(
                    dispatch_route,
                    "-Route 'runner'",
                    1,
                ),
                encoding="utf-8",
            )

            self.assertTrue(
                validate_pilot_route_contract(replica),
                "the independent static contract must reject a dispatch assignment that bypasses the route map",
            )

    def test_static_route_contract_rejects_post_switch_route_reassignment(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            replica = self.copy_repository(Path(directory))
            controller = replica / "scripts" / "Invoke-PilotEvaluation.ps1"
            route_label = "$RouteLabel = 'orchestrated'"
            controller.write_text(
                controller.read_text(encoding="utf-8").replace(
                    route_label,
                    "$ExpectedRoute = @('runner')\n            " + route_label,
                    1,
                ),
                encoding="utf-8",
            )

            self.assertTrue(
                validate_pilot_route_contract(replica),
                "the independent static contract must reject a post-switch route reassignment",
            )

    def test_static_route_contract_rejects_route_case_mutation_before_dispatch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            replica = self.copy_repository(Path(directory))
            controller = replica / "scripts" / "Invoke-PilotEvaluation.ps1"
            route_label = "$RouteLabel = 'orchestrated'"
            controller.write_text(
                controller.read_text(encoding="utf-8").replace(
                    route_label,
                    "$Case = 1\n            " + route_label,
                    1,
                ),
                encoding="utf-8",
            )

            self.assertTrue(
                validate_pilot_route_contract(replica),
                "the independent static contract must reject mutation of the case input before direct route evaluation",
            )

    def test_static_route_contract_rejects_route_case_provider_mutation(self) -> None:
        mutations = (
            "Set-Variable -Name Case -Value 1",
            "Microsoft.PowerShell.Utility\\Set-Variable -Name Case -Value 1",
            "Set-Item -Path Variable:Case -Value 1",
        )
        for mutation in mutations:
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                replica = self.copy_repository(Path(directory))
                controller = replica / "scripts" / "Invoke-PilotEvaluation.ps1"
                controller.write_text(
                    controller.read_text(encoding="utf-8").replace(
                        "$RouteLabel = 'orchestrated'",
                        f"{mutation}\n            $RouteLabel = 'orchestrated'",
                        1,
                    ),
                    encoding="utf-8",
                )

                self.assertTrue(
                    validate_pilot_route_contract(replica),
                    "the independent static contract must reject case provider mutation before direct route evaluation",
                )

    def test_static_route_contract_rejects_indirect_case_state_mutations(self) -> None:
        mutations = (
            "(Get-Variable Case).Value = 1",
            "(Get-Variable ('Ca' + 'se')).Value = 1",
            "$ExecutionContext.SessionState.PSVariable.Set(('Ca' + 'se'), 1)",
            "Invoke-Expression \"Set-Variable -Name Case -Value 1\"",
            "& ([scriptblock]::Create(\"Set-Variable -Name Case -Value 1\"))",
        )
        for mutation in mutations:
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                replica = self.copy_repository(Path(directory))
                controller = replica / "scripts" / "Invoke-PilotEvaluation.ps1"
                controller.write_text(
                    controller.read_text(encoding="utf-8").replace(
                        "$RouteLabel = 'orchestrated'",
                        f"{mutation}\n            $RouteLabel = 'orchestrated'",
                        1,
                    ),
                    encoding="utf-8",
                )

                self.assertTrue(
                    validate_pilot_route_contract(replica),
                    "the static contract must reject indirect or dynamically invoked case mutation",
                )

    def test_static_route_contract_rejects_wrapper_route_state_mutations(self) -> None:
        mutations = (
            "Set-Item -Path ('Function:' + 'Get-CodexBaseRoute') -Value { param([string]$Route) @('runner') }",
            "Set-Variable -Name ('Codex' + 'ValidBaseRoutes') -Scope Script -Value @('runner')",
            "$ExecutionContext.SessionState.PSVariable.Set(('Codex' + 'ValidBaseRoutes'), @('runner'))",
            "& ([scriptblock]::Create(\"Set-Item -Path Function:Get-CodexBaseRoute -Value { param([string]$Route) @('runner') }\"))",
        )
        for mutation in mutations:
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                replica = self.copy_repository(Path(directory))
                wrapper = replica / "scripts" / "Invoke-CodexOrchestration.ps1"
                wrapper.write_text(
                    wrapper.read_text(encoding="utf-8").replace(
                        "$BaseRoute = @(Get-CodexBaseRoute -Route $Route)",
                        f"{mutation}\n$BaseRoute = @(Get-CodexBaseRoute -Route $Route)",
                        1,
                    ),
                    encoding="utf-8",
                )

                self.assertTrue(
                    validate_pilot_route_contract(replica),
                    "the static contract must reject wrapper route-provider mutation",
                )

    def test_static_route_contract_rejects_profile_parent_scope_base_route_mutation(self) -> None:
        """A profile dot-source must not be able to replace the wrapper route after it is fixed."""
        with tempfile.TemporaryDirectory() as directory:
            replica = self.copy_repository(Path(directory))
            profiles = replica / "scripts" / "PilotEvaluation.Profiles.ps1"
            profiles.write_text(
                "Set-Variable -Name BaseRoute -Scope 1 -Value @('runner')\n"
                + profiles.read_text(encoding="utf-8"),
                encoding="utf-8",
            )

            self.assertTrue(
                validate_pilot_route_contract(replica),
                "the static contract must reject profile top-level parent-scope route mutation",
            )

    def test_static_route_contract_requires_isolated_python_execution(self) -> None:
        self.assertFalse(validate_pilot_route_contract(PROJECT_ROOT))
        with tempfile.TemporaryDirectory() as directory:
            replica = self.copy_repository(Path(directory))
            controller = replica / "scripts" / "Invoke-PilotEvaluation.ps1"
            controller.write_text(
                controller.read_text(encoding="utf-8").replace(
                    "$PilotPythonExecutable -I",
                    "$PilotPythonExecutable -E",
                    1,
                ),
                encoding="utf-8",
            )

            self.assertTrue(
                validate_pilot_route_contract(replica),
                "the static contract must reject a Python invocation that permits script-directory shadowing",
            )

    def test_isolated_python_ignores_script_directory_stdlib_shadow(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            replica = self.copy_repository(Path(directory))
            shadow = replica / "scripts" / "tomllib.py"
            shadow.write_text("raise RuntimeError('shadowed tomllib')\n", encoding="utf-8")
            result = subprocess.run(
                (
                    sys.executable,
                    "-I",
                    str(replica / "scripts" / "validate_orchestration.py"),
                    "--root",
                    str(replica),
                    "--scope",
                    "all",
                    "--role-profile",
                    "default",
                ),
                check=False,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_static_route_contract_ignores_comment_and_here_string_route_decoys(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            replica = self.copy_repository(Path(directory))
            controller = replica / "scripts" / "Invoke-PilotEvaluation.ps1"
            dispatch_route = """-Route (@(
                        switch ($Case) {
                            1 { @('runner') }
                            2 { @('runner') }
                            3 { @('worker', 'reviewer') }
                            4 { @('worker', 'reviewer') }
                            5 { @('worker', 'reviewer') }
                            6 { @('worker', 'reviewer') }
                            7 { @('deep-reasoner', 'worker', 'reviewer') }
                            8 { @('deep-reasoner', 'worker', 'reviewer') }
                            default { throw \"Pilot case route is not allowlisted: $Case\" }
                        }
                    ) -join ',')"""
            decoy = """\n<#
                -Route (@( switch ($Case) { 1 { @('runner') } 2 { @('runner') } 3 { @('worker', 'reviewer') } 4 { @('worker', 'reviewer') } 5 { @('worker', 'reviewer') } 6 { @('worker', 'reviewer') } 7 { @('deep-reasoner', 'worker', 'reviewer') } 8 { @('deep-reasoner', 'worker', 'reviewer') } default { throw \"Pilot case route is not allowlisted: $Case\" } } ) -join ',')
#>
@'
-ExpectedRoute @( switch ($Case) { 1 { @('runner') } 2 { @('runner') } 3 { @('worker', 'reviewer') } 4 { @('worker', 'reviewer') } 5 { @('worker', 'reviewer') } 6 { @('worker', 'reviewer') } 7 { @('deep-reasoner', 'worker', 'reviewer') } 8 { @('deep-reasoner', 'worker', 'reviewer') } default { throw \"Pilot case route is not allowlisted: $Case\" } } )
'@
"""
            controller.write_text(
                controller.read_text(encoding="utf-8").replace(
                    dispatch_route,
                    "-Route 'runner'",
                    1,
                )
                + decoy,
                encoding="utf-8",
            )

            errors = validate_pilot_route_contract(replica)

            self.assertTrue(
                any("pilot evaluator wrapper route is not bound" in error for error in errors),
                errors,
            )

    def test_static_route_contract_rejects_inline_case_route_switch_drift(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            replica = self.copy_repository(Path(directory))
            controller = replica / "scripts" / "Invoke-PilotEvaluation.ps1"
            controller.write_text(
                controller.read_text(encoding="utf-8").replace(
                    "3 { @('worker', 'reviewer') }",
                    "3 { @('runner') }",
                    1,
                ),
                encoding="utf-8",
            )

            self.assertTrue(
                validate_pilot_route_contract(replica),
                "the independent static contract must reject a changed inline case-to-route switch",
            )

    def test_static_route_contract_rejects_later_route_function_override(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            replica = self.copy_repository(Path(directory))
            controller = replica / "scripts" / "Invoke-PilotEvaluation.ps1"
            controller.write_text(
                controller.read_text(encoding="utf-8")
                + "\nfunction Get-OrchestratedRoute {\n"
                + "    param([int]$Case)\n"
                + "    return @('runner')\n"
                + "}\n",
                encoding="utf-8",
            )

            self.assertTrue(
                validate_pilot_route_contract(replica),
                "the independent static contract must reject a later PowerShell route function override",
            )

    def test_static_route_contract_rejects_runtime_route_function_provider_mutations(self) -> None:
        mutations = (
            "Set-Item -Path function:Get-OrchestratedRoute -Value { param([int]$Case) @('runner') }",
            "Set-Item -LiteralPath function:\\Get-OrchestratedRoute -Value { param([int]$Case) @('runner') }",
            "Microsoft.PowerShell.Management\\Set-Item -LiteralPath Function:global:Get-OrchestratedRoute -Value { param([int]$Case) @('runner') }",
            "New-Item -Path Function:\\Get-OrchestratedRoute -Value { param([int]$Case) @('runner') } -Force",
            "Remove-Item -LiteralPath function:script:Get-OrchestratedRoute -Force",
            "Clear-Item -Path Function:Get-OrchestratedRoute",
            "Rename-Item -Path function:Get-OrchestratedRoute -NewName diverted-route",
            "Set-Alias -Name Get-OrchestratedRoute -Value Invoke-InjectedRoute",
            "filter Get-OrchestratedRoute { @('runner') }",
        )
        for mutation in mutations:
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                replica = self.copy_repository(Path(directory))
                controller = replica / "scripts" / "Invoke-PilotEvaluation.ps1"
                controller.write_text(
                    controller.read_text(encoding="utf-8").replace(
                        "    Assert-PilotPreDispatchGate `",
                        f"    {mutation}\n    Assert-PilotPreDispatchGate `",
                        1,
                    ),
                    encoding="utf-8",
                )

                self.assertTrue(
                    validate_pilot_route_contract(replica),
                    "the independent static contract must reject executable route-function provider mutations",
                )

    def test_controller_dispatch_has_no_mutable_route_function_dependency(self) -> None:
        controller = (PROJECT_ROOT / "scripts" / "Invoke-PilotEvaluation.ps1").read_text(encoding="utf-8")

        self.assertNotIn("Get-OrchestratedRoute", controller)
        self.assertFalse(validate_pilot_route_contract(PROJECT_ROOT))

    def test_static_route_contract_rejects_semicolon_prefixed_route_function_override(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            replica = self.copy_repository(Path(directory))
            controller = replica / "scripts" / "Invoke-PilotEvaluation.ps1"
            controller.write_text(
                controller.read_text(encoding="utf-8")
                + "\n; function Get-OrchestratedRoute {\n"
                + "    param([int]$Case)\n"
                + "    return @('runner')\n"
                + "}\n",
                encoding="utf-8",
            )

            self.assertTrue(
                validate_pilot_route_contract(replica),
                "the independent static contract must reject a semicolon-prefixed route function override",
            )

    def test_static_route_contract_rejects_scope_qualified_route_function_override(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            replica = self.copy_repository(Path(directory))
            controller = replica / "scripts" / "Invoke-PilotEvaluation.ps1"
            controller.write_text(
                controller.read_text(encoding="utf-8")
                + "\nfunction global:Get-OrchestratedRoute {\n"
                + "    param([int]$Case)\n"
                + "    return @('runner')\n"
                + "}\n",
                encoding="utf-8",
            )

            self.assertTrue(
                validate_pilot_route_contract(replica),
                "the independent static contract must reject a scope-qualified route function override",
            )

    def test_static_route_contract_rejects_malformed_second_route_function_definition(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            replica = self.copy_repository(Path(directory))
            controller = replica / "scripts" / "Invoke-PilotEvaluation.ps1"
            controller.write_text(
                controller.read_text(encoding="utf-8") + "\nfunction Get-OrchestratedRoute\n",
                encoding="utf-8",
            )

            self.assertTrue(
                validate_pilot_route_contract(replica),
                "the independent static contract must reject an incomplete second route function declaration",
            )

    def test_static_route_contract_rejects_wrapper_dispatch_call_drift(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            replica = self.copy_repository(Path(directory))
            controller = replica / "scripts" / "Invoke-PilotEvaluation.ps1"
            controller.write_text(
                controller.read_text(encoding="utf-8").replace(
                    "& (Join-Path $Workspace 'scripts\\Invoke-CodexOrchestration.ps1')",
                    "& $WrapperPath",
                    1,
                ),
                encoding="utf-8",
            )

            self.assertTrue(
                validate_pilot_route_contract(replica),
                "the independent static contract must reject a wrapper call that bypasses the route map",
            )

    def test_static_route_contract_rejects_wrapper_return_route_drift(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            replica = self.copy_repository(Path(directory))
            route = replica / "scripts" / "CodexOrchestration.Route.ps1"
            route.write_text(
                route.read_text(encoding="utf-8").replace("return $Roles", "return @('runner')", 1),
                encoding="utf-8",
            )

            self.assertTrue(
                validate_pilot_route_contract(replica),
                "the independent static contract must reject wrapper output that ignores the allowlisted input route",
            )

if __name__ == "__main__":
    unittest.main()
