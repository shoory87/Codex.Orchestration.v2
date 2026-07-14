from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from tests.pilot_evaluation_test_support import PilotEvaluationTestCase


class PilotTrustedPythonTests(PilotEvaluationTestCase):
    def create_python_shadow(self, suffix: str) -> tuple[Path, Path]:
        shadow_root = self.root.parent / f"{self.root.name}-{suffix}-python-shadow"
        shadow_root.mkdir()
        self.addCleanup(shutil.rmtree, shadow_root, ignore_errors=True)
        marker = shadow_root / "untrusted-python-ran.txt"
        shadow_source = (
            "using System;\n"
            "using System.IO;\n"
            "public static class Program { public static void Main() {\n"
            "  File.WriteAllText(Environment.GetEnvironmentVariable(\"PILOT_PYTHON_SHADOW_MARKER\"), \"shadowed\");\n"
            "} }\n"
        )
        build_environment = os.environ.copy()
        build_environment["PILOT_PYTHON_SHADOW_SOURCE"] = shadow_source
        build_environment["PILOT_PYTHON_SHADOW_EXE"] = str(shadow_root / "python.exe")
        build = subprocess.run(
            (
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                "Add-Type -TypeDefinition $env:PILOT_PYTHON_SHADOW_SOURCE "
                "-OutputAssembly $env:PILOT_PYTHON_SHADOW_EXE -OutputType ConsoleApplication",
            ),
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=build_environment,
        )
        self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
        self.assertTrue(shadow_root.joinpath("python.exe").is_file())
        return shadow_root, marker

    def test_pre_dispatch_static_validation_ignores_distinct_path_shadowed_python(self) -> None:
        shadow_root, marker = self.create_python_shadow("pre-dispatch")
        controller_cwd = self.root.parent / f"{self.root.name}-trusted-python-controller-cwd"
        controller_cwd.mkdir()
        self.addCleanup(shutil.rmtree, controller_cwd, ignore_errors=True)
        path = os.pathsep.join(
            (str(shadow_root), str(self.bin_dir), str(Path(sys.executable).resolve().parent), os.environ["PATH"])
        )

        result = self.run_runner(
            "-Mode", "baseline", "-Cases", "1", "-RunId", "trusted-static-python",
            environment={"PATH": path, "PILOT_PYTHON_SHADOW_MARKER": str(marker)},
            cwd=controller_cwd,
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(marker.exists(), "static validation must not launch a PATH-shadowed Python")

    def test_case_static_validation_ignores_distinct_path_shadowed_python(self) -> None:
        shadow_root, marker = self.create_python_shadow("case")
        controller_cwd = self.root.parent / f"{self.root.name}-trusted-python-case-controller-cwd"
        controller_cwd.mkdir()
        self.addCleanup(shutil.rmtree, controller_cwd, ignore_errors=True)
        path = os.pathsep.join(
            (str(shadow_root), str(self.bin_dir), str(Path(sys.executable).resolve().parent), os.environ["PATH"])
        )

        result = self.run_runner(
            "-Mode", "baseline", "-Cases", "3", "-RunId", "trusted-case-static-python",
            environment={"PATH": path, "PILOT_PYTHON_SHADOW_MARKER": str(marker)},
            cwd=controller_cwd,
        )

        self.assertFalse(marker.exists(), "case validation must not launch a PATH-shadowed Python")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_pre_dispatch_static_validation_ignores_pythonpath_tomllib_shadow(self) -> None:
        shadow_root = self.root.parent / f"{self.root.name}-pythonpath-tomllib-shadow"
        shadow_root.mkdir()
        self.addCleanup(shutil.rmtree, shadow_root, ignore_errors=True)
        marker = shadow_root / "pythonpath-tomllib-ran.txt"
        shadow_module = shadow_root / "tomllib.py"
        shadow_module.write_text(
            "from pathlib import Path\n"
            "import os\n"
            "Path(os.environ['PILOT_PYTHONPATH_MARKER']).write_text('shadowed', encoding='utf-8')\n",
            encoding="utf-8",
        )
        validator = self.root / "scripts" / "validate_orchestration.py"
        validator.write_text("import tomllib\nraise SystemExit(0)\n", encoding="utf-8")
        self.git("add", "scripts/validate_orchestration.py")
        self.git("commit", "--quiet", "-m", "fixture pythonpath validator")
        environment = {
            "PYTHONPATH": str(shadow_root),
            "PILOT_PYTHONPATH_MARKER": str(marker),
        }

        control_environment = os.environ.copy()
        control_environment.update(environment)
        control = subprocess.run(
            (str(Path(sys.executable).resolve()), str(validator)),
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=control_environment,
        )

        self.assertEqual(control.returncode, 0, control.stdout + control.stderr)
        self.assertTrue(marker.exists(), "the test shadow must execute without Python environment isolation")
        marker.unlink()
        result = self.run_runner(
            "-Mode", "baseline", "-Cases", "1", "-RunId", "pythonpath-tomllib-isolated",
            environment=environment,
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(marker.exists(), "pre-dispatch validation must use Python -E to ignore PYTHONPATH")

    def test_rejects_unsigned_hkcu_pythoncore_candidate_before_execution(self) -> None:
        shadow_root, marker = self.create_python_shadow("hkcu-pythoncore")
        registry_key = r"HKCU:\SOFTWARE\Python\PythonCore\CodexPilotUntrustedTest"
        script = r'''
$ErrorActionPreference = 'Stop'
. (Join-Path $env:PILOT_TRUST_ROOT 'scripts\PilotEvaluation.SafeIO.ps1')
. (Join-Path $env:PILOT_TRUST_ROOT 'scripts\CodexOrchestration.Common.ps1')
. (Join-Path $env:PILOT_TRUST_ROOT 'scripts\PilotEvaluation.Common.ps1')
$registryKey = $env:PILOT_TRUST_REGISTRY_KEY
if (Test-Path -LiteralPath $registryKey) { throw "test registry key already exists: $registryKey" }
$installPath = Join-Path $registryKey 'InstallPath'
$rejected = $false
try {
    New-Item -Path $installPath -Force | Out-Null
    New-ItemProperty -LiteralPath $installPath -Name 'ExecutablePath' -Value $env:PILOT_TRUST_UNTRUSTED_PYTHON -PropertyType String -Force | Out-Null
    $discovered = @(
        Get-PilotHostPythonExecutableCandidates |
            Where-Object { $_ -ceq $env:PILOT_TRUST_UNTRUSTED_PYTHON }
    )
    if ($discovered.Count -ne 1) { throw 'test HKCU candidate was not discovered exactly once' }
    function Get-PilotHostPythonExecutableCandidates { return @($discovered[0]) }
    try {
        $resolved = Resolve-PilotTrustedPythonExecutable `
            -Workspace $env:PILOT_TRUST_ROOT `
            -ControllerDirectory $env:PILOT_TRUST_CONTROLLER
        & $resolved '-c' 'ignored'
        throw 'unsigned HKCU PythonCore candidate was accepted and executed'
    }
    catch {
        if ($_.Exception.Message -like 'No trusted Python executable*') {
            $rejected = $true
        }
        else {
            throw
        }
    }
}
finally {
    Remove-Item -LiteralPath $registryKey -Recurse -Force -ErrorAction SilentlyContinue
}
if (-not $rejected) { throw 'unsigned HKCU PythonCore candidate was not rejected' }
if (Test-Path -LiteralPath $env:PILOT_PYTHON_SHADOW_MARKER) { throw 'unsigned HKCU PythonCore candidate executed' }
'''
        controller_cwd = self.root.parent / f"{self.root.name}-trusted-python-registry-controller-cwd"
        controller_cwd.mkdir()
        self.addCleanup(shutil.rmtree, controller_cwd, ignore_errors=True)
        environment = os.environ.copy()
        environment.update(
            {
                "PILOT_TRUST_ROOT": str(self.root),
                "PILOT_TRUST_CONTROLLER": str(controller_cwd),
                "PILOT_TRUST_REGISTRY_KEY": registry_key,
                "PILOT_TRUST_UNTRUSTED_PYTHON": str(shadow_root / "python.exe"),
                "PILOT_PYTHON_SHADOW_MARKER": str(marker),
            }
        )

        result = subprocess.run(
            ("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script),
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(marker.exists())
