from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any


PROJECT_EXPECTED: dict[tuple[str, ...], Any] = {
    ("model",): "gpt-5.6-sol",
    ("model_reasoning_effort",): "high",
    ("sandbox_mode",): "read-only",
    ("agents", "max_threads"): 4,
    ("agents", "max_depth"): 1,
}

AGENT_EXPECTED: dict[str, dict[str, str]] = {
    "deep-reasoner": {
        "model": "gpt-5.6-sol",
        "model_reasoning_effort": "xhigh",
        "sandbox_mode": "read-only",
    },
    "worker": {
        "model": "gpt-5.6-terra",
        "model_reasoning_effort": "medium",
        "sandbox_mode": "workspace-write",
    },
    "runner": {
        "model": "gpt-5.6-luna",
        "model_reasoning_effort": "low",
        "sandbox_mode": "read-only",
    },
    "reviewer": {
        "model": "gpt-5.6-terra",
        "model_reasoning_effort": "high",
        "sandbox_mode": "read-only",
    },
}

SKILL_MARKERS = (
    "name: codex-orchestrator",
    "deep-reasoner",
    "worker",
    "runner",
    "reviewer",
    "overlapping workers",
    "status, files, validation, risks, and next action",
)

PROFILE_ROLE_NAMES = ("deep-reasoner", "worker", "runner", "reviewer")
PROFILE_TUPLE_FIELDS = ("role", "model", "reasoning_effort")
PROFILE_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
PILOT_PROFILE_EXPECTED: dict[str, dict[str, tuple[str, str]]] = {
    "default": {
        "deep-reasoner": ("gpt-5.6-sol", "xhigh"),
        "worker": ("gpt-5.6-terra", "medium"),
        "runner": ("gpt-5.6-luna", "low"),
        "reviewer": ("gpt-5.6-terra", "high"),
    },
    "p2-worker-luna-reviewer-medium": {
        "deep-reasoner": ("gpt-5.6-sol", "xhigh"),
        "worker": ("gpt-5.6-luna", "medium"),
        "runner": ("gpt-5.6-luna", "medium"),
        "reviewer": ("gpt-5.6-terra", "medium"),
    },
}
PILOT_CASE_ROUTE_EXPECTED: dict[tuple[int, ...], tuple[str, ...]] = {
    (1, 2): ("runner",),
    (3, 4, 5, 6): ("worker", "reviewer"),
    (7, 8): ("deep-reasoner", "worker", "reviewer"),
}
PILOT_ROUTE_SWITCH_EXPECTED = (
    "@( switch ($Case) { "
    "1 { @('runner') } 2 { @('runner') } "
    "3 { @('worker', 'reviewer') } 4 { @('worker', 'reviewer') } "
    "5 { @('worker', 'reviewer') } 6 { @('worker', 'reviewer') } "
    "7 { @('deep-reasoner', 'worker', 'reviewer') } "
    "8 { @('deep-reasoner', 'worker', 'reviewer') } "
    "default { throw \"Pilot case route is not allowlisted: $Case\" } } )"
)
PILOT_WRAPPER_PATH_EXPRESSION_EXPECTED = "(Join-Path $Workspace 'scripts\\Invoke-CodexOrchestration.ps1')"
PILOT_WRAPPER_ROUTE_EXPRESSION_EXPECTED = f"({PILOT_ROUTE_SWITCH_EXPECTED} -join ',')"
PILOT_ROUTE_ALLOWLIST_EXPECTED = "@( 'runner', 'worker,reviewer', 'deep-reasoner,worker,reviewer' )"
PILOT_ROUTE_ROLE_SPLIT_EXPECTED = "@($Route -split ',' | ForEach-Object { $_.Trim() })"
PILOT_ROUTE_KEY_EXPECTED = "$Roles -join ','"
PILOT_ROUTE_MEMBERSHIP_EXPECTED = "$script:CodexValidBaseRoutes -cnotcontains $RouteKey"
PILOT_ROUTE_STATE_SYMBOLS = frozenset(("case", "codexvalidbaseroutes"))
PILOT_ROUTE_STATE_MUTATOR_COMMANDS = frozenset(
    (
        "set-variable",
        "new-variable",
        "remove-variable",
        "clear-variable",
        "set-alias",
        "new-alias",
        "remove-alias",
        "set-item",
        "clear-item",
        "rename-item",
        "copy-item",
        "move-item",
        "invoke-expression",
        "invoke-command",
        "start-job",
        "start-process",
    )
)
PILOT_ROUTE_STATE_PROVIDER_COMMANDS = frozenset(("new-item", "remove-item", "set-content", "add-content", "clear-content"))
PILOT_ROUTE_STATE_UNSAFE_MEMBERS = frozenset(("psvariable", "sessionstate", "invokecommand", "invokescript"))
PILOT_ROUTE_STATE_UNSAFE_TYPES = frozenset(("scriptblock", "powershell", "runspace"))
PILOT_CONTROLLER_DOT_SOURCES = frozenset(
    (
        "(Join-Path $PSScriptRoot 'PilotEvaluation.Common.ps1')",
        "(Join-Path $PSScriptRoot 'CodexOrchestration.Common.ps1')",
        "(Join-Path $PSScriptRoot 'PilotEvaluation.SafeIO.ps1')",
        "(Join-Path $PSScriptRoot 'PilotEvaluation.Profiles.ps1')",
        "(Join-Path $PSScriptRoot 'PilotEvaluation.RunRoots.ps1')",
        "(Join-Path $PSScriptRoot 'PilotEvaluation.RolloutIO.ps1')",
        "(Join-Path $PSScriptRoot 'PilotEvaluation.RolloutValidation.ps1')",
        "(Join-Path $PSScriptRoot 'PilotEvaluation.RouteValidation.ps1')",
        "(Join-Path $PSScriptRoot 'PilotEvaluation.StaticValidation.ps1')",
        "(Join-Path $PSScriptRoot 'PilotEvaluation.Cases.ps1')",
        "(Join-Path $PSScriptRoot 'PilotEvaluation.ProcessEvidence.ps1')",
        "(Join-Path $PSScriptRoot 'PilotEvaluation.CommandEvidence.ps1')",
        "(Join-Path $PSScriptRoot 'PilotEvaluation.CacheEvidence.ps1')",
        "(Join-Path $PSScriptRoot 'PilotEvaluation.Acceptance.ps1')",
        "(Join-Path $PSScriptRoot 'PilotEvaluation.Execution.ps1')",
    )
)
PILOT_WRAPPER_DOT_SOURCES = frozenset(
    (
        "(Join-Path $PSScriptRoot 'CodexOrchestration.Session.ps1')",
        "(Join-Path $PSScriptRoot 'CodexOrchestration.Route.ps1')",
        "(Join-Path $PSScriptRoot 'PilotEvaluation.SafeIO.ps1')",
        "(Join-Path $PSScriptRoot 'PilotEvaluation.Profiles.ps1')",
    )
)


def _load_toml(path: Path) -> tuple[dict[str, Any], list[str]]:
    if not path.is_file():
        return {}, [f"missing file: {path.as_posix()}"]
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle), []
    except tomllib.TOMLDecodeError as exc:
        return {}, [f"invalid TOML in {path.as_posix()}: {exc}"]


def _read_nested(data: dict[str, Any], keys: tuple[str, ...]) -> Any:
    current: Any = data
    for key in keys:
        if not isinstance(current, dict) or key not in current:
            return None
        current = current[key]
    return current


def _pilot_profile_payload(profile_name: str) -> dict[str, Any] | None:
    """Return the immutable Python-side profile payload for an allowlisted name."""
    tuples = PILOT_PROFILE_EXPECTED.get(profile_name)
    if tuples is None:
        return None
    canonical_lines = [f"name={profile_name}"] + [
        f"role={role};model={model};reasoning_effort={effort}"
        for role, (model, effort) in tuples.items()
    ]
    return {
        "name": profile_name,
        "sha256": hashlib.sha256("\n".join(canonical_lines).encode("utf-8")).hexdigest(),
        "tuples": [
            {"role": role, "model": model, "reasoning_effort": effort}
            for role, (model, effort) in tuples.items()
        ],
    }


def _is_safe_regular_file(root: Path, path: Path) -> bool:
    """Reject a missing, linked, reparse-point, or out-of-root static input."""
    try:
        root_path = root.resolve(strict=True)
        path.relative_to(root_path)
        current = root_path
        for component in path.relative_to(root_path).parts:
            current /= component
            info = os.lstat(current)
            attributes = getattr(info, "st_file_attributes", 0)
            reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
            if stat.S_ISLNK(info.st_mode) or attributes & reparse_flag:
                return False
        return path.is_file()
    except (OSError, ValueError):
        return False


def validate_pilot_profile_manifest(root: Path, profile_name: str) -> list[str]:
    """Independently bind the profile name, exact tuples, and normalized hash."""
    expected_payload = _pilot_profile_payload(profile_name)
    if expected_payload is None:
        return ["pilot role profile is not allowlisted"]
    manifest_path = root / "references" / "pilot-role-profiles.toml"
    if not _is_safe_regular_file(root, manifest_path):
        return ["pilot role profile manifest is not a safe regular file beneath the repository root"]
    manifest, manifest_errors = _load_toml(manifest_path)
    if manifest_errors:
        return manifest_errors
    expected_manifest = {
        "profile": {
            name: {
                role: {"model": model, "reasoning_effort": effort}
                for role, (model, effort) in tuples.items()
            }
            for name, tuples in PILOT_PROFILE_EXPECTED.items()
        }
    }
    if manifest != expected_manifest:
        return ["pilot role profile manifest does not match the immutable tuple contract"]
    if not PROFILE_SHA256_RE.fullmatch(str(expected_payload["sha256"])):
        return ["pilot role profile canonical hash is invalid"]
    return []


def _trusted_powershell_executable() -> tuple[Path | None, list[str]]:
    """Resolve only the Windows system PowerShell binary, never CWD or PATH."""
    if os.name != "nt":
        return None, ["trusted system PowerShell is unavailable on this platform"]
    buffer = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetSystemDirectoryW(buffer, len(buffer))
    if length == 0 or length >= len(buffer):
        return None, ["trusted system PowerShell directory could not be resolved"]
    system_directory = Path(buffer.value)
    candidate = system_directory / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    try:
        resolved_system = system_directory.resolve(strict=True)
        resolved_candidate = candidate.resolve(strict=True)
        if (
            not candidate.is_absolute()
            or candidate.name.casefold() != "powershell.exe"
            or not resolved_candidate.is_file()
            or not resolved_candidate.is_relative_to(resolved_system)
        ):
            return None, ["trusted system PowerShell candidate is unsafe or missing"]
    except OSError:
        return None, ["trusted system PowerShell candidate is unsafe or missing"]
    return resolved_candidate, []


def _resolve_pilot_role_profile(root: Path, profile_name: str) -> tuple[dict[str, Any] | None, list[str]]:
    """Cross-check the PowerShell resolver against the independent immutable contract."""
    expected_payload = _pilot_profile_payload(profile_name)
    if expected_payload is None:
        return None, ["pilot role profile is not allowlisted"]
    powershell, powershell_errors = _trusted_powershell_executable()
    if powershell is None:
        return None, powershell_errors
    environment = os.environ.copy()
    environment["PILOT_STATIC_PROFILE_ROOT"] = str(root)
    environment["PILOT_STATIC_PROFILE_NAME"] = profile_name
    script = (
        "$ErrorActionPreference = 'Stop'; "
        ". (Join-Path $env:PILOT_STATIC_PROFILE_ROOT 'scripts\\PilotEvaluation.SafeIO.ps1'); "
        ". (Join-Path $env:PILOT_STATIC_PROFILE_ROOT 'scripts\\PilotEvaluation.Profiles.ps1'); "
        "Resolve-PilotRoleProfile -Root $env:PILOT_STATIC_PROFILE_ROOT "
        "-RoleProfile $env:PILOT_STATIC_PROFILE_NAME | ConvertTo-Json -Depth 5 -Compress"
    )
    try:
        result = subprocess.run(
            (str(powershell), "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script),
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None, ["pilot role profile could not be resolved by the canonical resolver"]
    if result.returncode != 0:
        return None, ["pilot role profile is not an allowlisted canonical profile"]
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None, ["canonical pilot role profile resolver returned invalid JSON"]
    if not isinstance(payload, dict):
        return None, ["canonical pilot role profile resolver returned a non-object"]
    if payload != expected_payload:
        return None, ["canonical pilot role profile resolver disagrees with the immutable profile contract"]
    return payload, []


def validate_role_profile(root: Path, profile_name: str) -> list[str]:
    """Check the selected named profile and its complete resolved tuple map."""
    manifest_errors = validate_pilot_profile_manifest(root, profile_name)
    if manifest_errors:
        return manifest_errors
    profile, errors = _resolve_pilot_role_profile(root, profile_name)
    if profile is None:
        return errors
    if set(profile) != {"name", "sha256", "tuples"}:
        return [*errors, "canonical pilot role profile fields are invalid"]
    if profile["name"] != profile_name or not isinstance(profile["name"], str):
        errors.append("canonical pilot role profile name is invalid")
    if not isinstance(profile["sha256"], str) or PROFILE_SHA256_RE.fullmatch(profile["sha256"]) is None:
        errors.append("canonical pilot role profile hash is invalid")
    tuples = profile["tuples"]
    if not isinstance(tuples, list) or len(tuples) != len(PROFILE_ROLE_NAMES):
        return [*errors, "canonical pilot role profile tuples are incomplete"]
    observed_roles: list[str] = []
    for tuple_value in tuples:
        if not isinstance(tuple_value, dict) or set(tuple_value) != set(PROFILE_TUPLE_FIELDS):
            errors.append("canonical pilot role profile tuple fields are invalid")
            continue
        role = tuple_value["role"]
        model = tuple_value["model"]
        reasoning_effort = tuple_value["reasoning_effort"]
        if not all(isinstance(value, str) and value.strip() for value in (role, model, reasoning_effort)):
            errors.append("canonical pilot role profile tuple values are invalid")
            continue
        observed_roles.append(role)
    if tuple(observed_roles) != PROFILE_ROLE_NAMES:
        errors.append("canonical pilot role profile tuple roles are invalid")
    return errors


def _normalize_powershell_ast_text(value: str) -> str:
    """Normalize AST extent whitespace without inspecting comments or source text directly."""
    return " ".join(value.split())


def _parse_powershell_ast(path: Path) -> tuple[dict[str, Any] | None, list[str]]:
    """Parse an untrusted PowerShell file with the trusted system parser without executing it."""
    powershell, powershell_errors = _trusted_powershell_executable()
    if powershell is None:
        return None, powershell_errors
    environment = os.environ.copy()
    environment["PILOT_STATIC_AST_PATH"] = str(path)
    script = r'''
$ErrorActionPreference = 'Stop'
$tokens = $null
$parseErrors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile(
    $env:PILOT_STATIC_AST_PATH,
    [ref]$tokens,
    [ref]$parseErrors
)
function Convert-PilotAstStatement {
    param([Parameter(Mandatory = $true)][System.Management.Automation.Language.StatementAst]$Statement)
    [pscustomobject]@{
        type = $Statement.GetType().Name
        text = $Statement.Extent.Text
        conditions = if ($Statement -is [System.Management.Automation.Language.IfStatementAst]) {
            @($Statement.Clauses | ForEach-Object { $_.Item1.Extent.Text })
        }
        else {
            @()
        }
    }
}
function Get-PilotAstVariableNames {
    param([Parameter(Mandatory = $true)][System.Management.Automation.Language.Ast]$Node)
    return @(
        $Node.FindAll({ param($Candidate) $Candidate -is [System.Management.Automation.Language.VariableExpressionAst] }, $true) |
            ForEach-Object { $_.VariablePath.UserPath }
    )
}
function Get-PilotAstMemberNames {
    param([Parameter(Mandatory = $true)][System.Management.Automation.Language.Ast]$Node)
    return @(
        $Node.FindAll({ param($Candidate) $Candidate -is [System.Management.Automation.Language.MemberExpressionAst] }, $true) |
            ForEach-Object { $_.Member.Extent.Text }
    )
}
function Get-PilotAstTypeNames {
    param([Parameter(Mandatory = $true)][System.Management.Automation.Language.Ast]$Node)
    return @(
        $Node.FindAll({ param($Candidate) $Candidate -is [System.Management.Automation.Language.TypeExpressionAst] }, $true) |
            ForEach-Object { $_.TypeName.FullName }
    )
}
$payload = [pscustomobject]@{
    errors = @($parseErrors | ForEach-Object { $_.Message })
    variables = @(
        $ast.FindAll({ param($Node) $Node -is [System.Management.Automation.Language.VariableExpressionAst] }, $true) |
            ForEach-Object { $_.Extent.Text }
    )
    assignments = @(
        $ast.FindAll({ param($Node) $Node -is [System.Management.Automation.Language.AssignmentStatementAst] }, $true) |
            ForEach-Object {
                [pscustomobject]@{
                    left_type = $_.Left.GetType().Name
                    left = $_.Left.Extent.Text
                    right_type = $_.Right.GetType().Name
                    right = $_.Right.Extent.Text
                    left_variables = @(Get-PilotAstVariableNames -Node $_.Left)
                    left_members = @(Get-PilotAstMemberNames -Node $_.Left)
                }
            }
    )
    commands = @(
        $ast.FindAll({ param($Node) $Node -is [System.Management.Automation.Language.CommandAst] }, $true) |
            ForEach-Object {
                [pscustomobject]@{
                    name = $_.GetCommandName()
                    invocation_operator = $_.InvocationOperator.ToString()
                    elements = @(
                        $_.CommandElements | ForEach-Object {
                            [pscustomobject]@{
                                type = $_.GetType().Name
                                text = $_.Extent.Text
                            }
                        }
                    )
                }
            }
    )
    member_invocations = @(
        $ast.FindAll({ param($Node) $Node -is [System.Management.Automation.Language.InvokeMemberExpressionAst] }, $true) |
            ForEach-Object {
                [pscustomobject]@{
                    member = $_.Member.Extent.Text
                    target_variables = @(Get-PilotAstVariableNames -Node $_.Expression)
                    target_members = @(Get-PilotAstMemberNames -Node $_.Expression)
                    target_types = @(Get-PilotAstTypeNames -Node $_.Expression)
                }
            }
    )
    unary_mutations = @(
        $ast.FindAll({
            param($Node)
            $Node -is [System.Management.Automation.Language.UnaryExpressionAst] -and
            $Node.TokenKind.ToString() -in @('PlusPlus', 'MinusMinus')
        }, $true) |
            ForEach-Object {
                [pscustomobject]@{
                    token = $_.TokenKind.ToString()
                    target_variables = @(Get-PilotAstVariableNames -Node $_.Child)
                    target_members = @(Get-PilotAstMemberNames -Node $_.Child)
                }
            }
    )
    functions = @(
        $ast.FindAll({ param($Node) $Node -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true) |
            ForEach-Object {
                [pscustomobject]@{
                    name = $_.Name
                    is_filter = $_.IsFilter
                    statements = @($_.Body.EndBlock.Statements | ForEach-Object { Convert-PilotAstStatement -Statement $_ })
                }
            }
    )
}
$payload | ConvertTo-Json -Depth 12 -Compress
'''
    try:
        result = subprocess.run(
            (str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script),
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None, ["trusted PowerShell could not parse the pilot route contract"]
    if result.returncode != 0:
        return None, ["trusted PowerShell could not parse the pilot route contract"]
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None, ["trusted PowerShell returned invalid pilot route AST JSON"]
    if not isinstance(payload, dict):
        return None, ["trusted PowerShell returned an invalid pilot route AST"]
    errors = payload.get("errors")
    if not isinstance(errors, list) or any(not isinstance(error, str) for error in errors):
        return None, ["trusted PowerShell returned malformed pilot route AST errors"]
    if errors:
        return None, ["pilot route contract PowerShell syntax is invalid"]
    return payload, []


def _ast_collection(document: dict[str, Any], name: str) -> list[dict[str, Any]] | None:
    """Return one AST collection only when every serialized entry is an object."""
    value = document.get(name)
    if not isinstance(value, list) or any(not isinstance(entry, dict) for entry in value):
        return None
    return value


def _ast_command_parameter(command: dict[str, Any], name: str) -> dict[str, Any] | None:
    """Return the AST argument following one exact named PowerShell command parameter."""
    elements = command.get("elements")
    if not isinstance(elements, list):
        return None
    for index, element in enumerate(elements[:-1]):
        if (
            isinstance(element, dict)
            and element.get("type") == "CommandParameterAst"
            and isinstance(element.get("text"), str)
            and element["text"].casefold() == name.casefold()
            and isinstance(elements[index + 1], dict)
        ):
            return elements[index + 1]
    return None


def _ast_element_matches(element: dict[str, Any] | None, expected_type: str, expected_text: str) -> bool:
    """Match one PowerShell AST node by its semantic kind and normalized executable extent."""
    return (
        isinstance(element, dict)
        and element.get("type") == expected_type
        and isinstance(element.get("text"), str)
        and _normalize_powershell_ast_text(element["text"]) == expected_text
    )


def _has_retired_route_symbol_reference(document: dict[str, Any]) -> bool:
    """Reject executable AST references to the retired mutable route provider."""
    functions = _ast_collection(document, "functions")
    commands = _ast_collection(document, "commands")
    if functions is None or commands is None:
        return True
    for function in functions:
        name = function.get("name")
        if isinstance(name, str) and "get-orchestratedroute" in name.casefold():
            return True
    for command in commands:
        elements = command.get("elements")
        if not isinstance(elements, list):
            return True
        for element in elements:
            text = element.get("text") if isinstance(element, dict) else None
            if isinstance(text, str) and "get-orchestratedroute" in text.casefold():
                return True
    return False


def _normalize_powershell_symbol(value: str) -> str:
    """Return the case-insensitive unscoped name represented by one AST symbol."""
    return value.casefold().rsplit(":", 1)[-1]


def _ast_string_values(value: Any) -> tuple[str, ...] | None:
    """Read one trusted AST string collection without accepting malformed records."""
    if not isinstance(value, list) or any(not isinstance(entry, str) for entry in value):
        return None
    return tuple(value)


def _ast_command_signature(command: dict[str, Any]) -> tuple[tuple[str, str], ...] | None:
    """Return the typed, whitespace-normalized command elements from trusted AST JSON."""
    elements = command.get("elements")
    if not isinstance(elements, list):
        return None
    signature: list[tuple[str, str]] = []
    for element in elements:
        if not isinstance(element, dict):
            return None
        element_type = element.get("type")
        text = element.get("text")
        if not isinstance(element_type, str) or not isinstance(text, str):
            return None
        signature.append((element_type, _normalize_powershell_ast_text(text)))
    return tuple(signature)


def _is_safe_route_artifact_command(command: dict[str, Any]) -> bool:
    """Allow only the controller's fixed AST-shaped artifact file operations."""
    signature = _ast_command_signature(command)
    if signature is None:
        return False
    return signature in {
        (
            ("StringConstantExpressionAst", "New-Item"),
            ("CommandParameterAst", "-ItemType"),
            ("StringConstantExpressionAst", "File"),
            ("CommandParameterAst", "-Path"),
            ("VariableExpressionAst", "$PhaseDiagnosticsPath"),
        ),
        (
            ("StringConstantExpressionAst", "New-Item"),
            ("CommandParameterAst", "-ItemType"),
            ("StringConstantExpressionAst", "File"),
            ("CommandParameterAst", "-Path"),
            ("VariableExpressionAst", "$DiagnosticsPath"),
        ),
        (
            ("StringConstantExpressionAst", "New-Item"),
            ("CommandParameterAst", "-ItemType"),
            ("StringConstantExpressionAst", "File"),
            ("CommandParameterAst", "-Force"),
            ("CommandParameterAst", "-Path"),
            ("VariableExpressionAst", "$TelemetryPath"),
        ),
        (
            ("StringConstantExpressionAst", "New-Item"),
            ("CommandParameterAst", "-ItemType"),
            ("StringConstantExpressionAst", "File"),
            ("CommandParameterAst", "-Path"),
            ("VariableExpressionAst", "$ArtifactPath"),
        ),
        (
            ("StringConstantExpressionAst", "Set-Content"),
            ("CommandParameterAst", "-Encoding"),
            ("StringConstantExpressionAst", "UTF8"),
            ("CommandParameterAst", "-LiteralPath"),
            ("VariableExpressionAst", "$EventsPath"),
        ),
        (
            ("StringConstantExpressionAst", "Add-Content"),
            ("CommandParameterAst", "-Encoding"),
            ("StringConstantExpressionAst", "UTF8"),
            ("CommandParameterAst", "-LiteralPath"),
            ("VariableExpressionAst", "$DiagnosticsPath"),
        ),
        (
            ("StringConstantExpressionAst", "Remove-Item"),
            ("CommandParameterAst", "-LiteralPath"),
            ("VariableExpressionAst", "$RawDiagnosticsPath"),
            ("CommandParameterAst", "-Force"),
        ),
    }


def _is_allowed_route_dynamic_invocation(command: dict[str, Any], allowed_dot_sources: frozenset[str]) -> bool:
    """Accept only controller-owned AST invocations; reject script blocks and computed commands."""
    invocation_operator = command.get("invocation_operator")
    signature = _ast_command_signature(command)
    if not isinstance(invocation_operator, str) or signature is None or not signature:
        return False
    head_type, head_text = signature[0]
    match invocation_operator:
        case "Dot":
            return head_type == "ParenExpressionAst" and head_text in allowed_dot_sources
        case "Ampersand":
            return (head_type, head_text) in {
                ("VariableExpressionAst", "$PilotPythonExecutable"),
                ("VariableExpressionAst", "$PilotCodexExecutable"),
                ("ParenExpressionAst", PILOT_WRAPPER_PATH_EXPRESSION_EXPECTED),
            }
        case _:
            return False


def _has_route_state_unsafe_construct(
    document: dict[str, Any],
    allowed_dot_sources: frozenset[str],
    *,
    permits_canonical_route_initialization: bool,
) -> bool:
    """Fail closed on AST constructs that can replace the fixed case or route-state contract."""
    assignments = _ast_collection(document, "assignments")
    commands = _ast_collection(document, "commands")
    functions = _ast_collection(document, "functions")
    member_invocations = _ast_collection(document, "member_invocations")
    unary_mutations = _ast_collection(document, "unary_mutations")
    if any(value is None for value in (assignments, commands, functions, member_invocations, unary_mutations)):
        return True
    for assignment in assignments:
        left_variables = _ast_string_values(assignment.get("left_variables"))
        left_members = _ast_string_values(assignment.get("left_members"))
        if left_variables is None or left_members is None:
            return True
        protected_symbol = any(
            _normalize_powershell_symbol(variable) in PILOT_ROUTE_STATE_SYMBOLS for variable in left_variables
        )
        if protected_symbol and not permits_canonical_route_initialization:
            return True
        if any(member.casefold() in PILOT_ROUTE_STATE_UNSAFE_MEMBERS for member in left_members):
            return True
    for unary_mutation in unary_mutations:
        target_variables = _ast_string_values(unary_mutation.get("target_variables"))
        target_members = _ast_string_values(unary_mutation.get("target_members"))
        if target_variables is None or target_members is None:
            return True
        if target_variables or target_members:
            return True
    for member_invocation in member_invocations:
        member = member_invocation.get("member")
        target_variables = _ast_string_values(member_invocation.get("target_variables"))
        target_members = _ast_string_values(member_invocation.get("target_members"))
        target_types = _ast_string_values(member_invocation.get("target_types"))
        if not isinstance(member, str) or target_variables is None or target_members is None or target_types is None:
            return True
        if (
            any(variable.casefold() in {"executioncontext", "pscmdlet"} for variable in target_variables)
            or any(item.casefold() in PILOT_ROUTE_STATE_UNSAFE_MEMBERS for item in target_members)
            or any(item.casefold() in PILOT_ROUTE_STATE_UNSAFE_TYPES for item in target_types)
            or member.casefold() in {"invokescript", "invokeexpression"}
        ):
            return True
    for function in functions:
        name = function.get("name")
        if not isinstance(name, str):
            return True
        if _normalize_powershell_symbol(name) == "get-codexbaseroute" and not permits_canonical_route_initialization:
            return True
    for command in commands:
        name = command.get("name")
        invocation_operator = command.get("invocation_operator")
        if not isinstance(invocation_operator, str) or (name is not None and not isinstance(name, str)):
            return True
        if invocation_operator != "Unknown":
            if not _is_allowed_route_dynamic_invocation(command, allowed_dot_sources):
                return True
            continue
        if not isinstance(name, str):
            return True
        command_name = name.casefold()
        if command_name in PILOT_ROUTE_STATE_MUTATOR_COMMANDS or command_name == "get-variable":
            return True
        if command_name in PILOT_ROUTE_STATE_PROVIDER_COMMANDS and not _is_safe_route_artifact_command(command):
            return True
    return False


def _has_route_case_mutation(document: dict[str, Any]) -> bool:
    """Reject executable reassignment or provider mutation of the fixed loop case input."""
    assignments = _ast_collection(document, "assignments")
    commands = _ast_collection(document, "commands")
    if assignments is None or commands is None:
        return True
    if any(
        _normalize_powershell_ast_text(str(assignment.get("left", ""))).casefold() == "$case"
        for assignment in assignments
    ):
        return True
    for command in commands:
        elements = command.get("elements")
        if not isinstance(elements, list) or not elements or not isinstance(elements[0], dict):
            continue
        command_name = elements[0].get("text")
        if not isinstance(command_name, str):
            continue
        normalized_name = command_name.casefold().removeprefix("microsoft.powershell.utility\\")
        normalized_name = normalized_name.removeprefix("microsoft.powershell.management\\")
        if normalized_name not in {"set-variable", "new-variable", "remove-variable", "clear-variable", "set-item"}:
            continue
        for element in elements[1:]:
            text = element.get("text") if isinstance(element, dict) else None
            if not isinstance(text, str):
                continue
            normalized_text = _normalize_powershell_ast_text(text).strip("'\"").casefold()
            if normalized_text in {"case", "variable:case", "variable:\\case"}:
                return True
    return False


def _has_exact_route_function_contract(document: dict[str, Any]) -> bool:
    """Require the wrapper's AST to derive, allowlist, and return exactly the passed route roles."""
    assignments = _ast_collection(document, "assignments")
    functions = _ast_collection(document, "functions")
    if assignments is None or functions is None:
        return False
    allowlist_assignments = [
        assignment
        for assignment in assignments
        if _normalize_powershell_ast_text(str(assignment.get("left", ""))) == "$script:CodexValidBaseRoutes"
    ]
    if len(allowlist_assignments) != 1:
        return False
    allowlist = allowlist_assignments[0]
    if (
        allowlist.get("left_type") != "VariableExpressionAst"
        or allowlist.get("right_type") != "CommandExpressionAst"
        or _normalize_powershell_ast_text(str(allowlist.get("right", ""))) != PILOT_ROUTE_ALLOWLIST_EXPECTED
    ):
        return False
    route_functions = [
        function
        for function in functions
        if isinstance(function.get("name"), str) and function["name"].casefold() == "get-codexbaseroute"
    ]
    if len(route_functions) != 1 or route_functions[0].get("is_filter") is not False:
        return False
    statements = route_functions[0].get("statements")
    if not isinstance(statements, list) or len(statements) != 5 or any(not isinstance(item, dict) for item in statements):
        return False
    if (
        statements[0].get("type") != "AssignmentStatementAst"
        or _normalize_powershell_ast_text(str(statements[0].get("text", "")))
        != f"$Roles = {PILOT_ROUTE_ROLE_SPLIT_EXPECTED}"
        or statements[2].get("type") != "AssignmentStatementAst"
        or _normalize_powershell_ast_text(str(statements[2].get("text", "")))
        != f"$RouteKey = {PILOT_ROUTE_KEY_EXPECTED}"
        or statements[4].get("type") != "ReturnStatementAst"
        or _normalize_powershell_ast_text(str(statements[4].get("text", ""))) != "return $Roles"
    ):
        return False
    membership_conditions_value = statements[3].get("conditions")
    membership_conditions = (
        [membership_conditions_value]
        if isinstance(membership_conditions_value, str)
        else membership_conditions_value
    )
    return (
        statements[1].get("type") == "IfStatementAst"
        and statements[3].get("type") == "IfStatementAst"
        and isinstance(membership_conditions, list)
        and len(membership_conditions) == 1
        and isinstance(membership_conditions[0], str)
        and _normalize_powershell_ast_text(membership_conditions[0]) == PILOT_ROUTE_MEMBERSHIP_EXPECTED
    )


def validate_pilot_route_contract(root: Path) -> list[str]:
    """Require the evaluator controller and wrapper to preserve every fixed route."""
    controller_path = root / "scripts" / "Invoke-PilotEvaluation.ps1"
    wrapper_path = root / "scripts" / "Invoke-CodexOrchestration.ps1"
    route_path = root / "scripts" / "CodexOrchestration.Route.ps1"
    profile_path = root / "scripts" / "PilotEvaluation.Profiles.ps1"
    if not all(
        _is_safe_regular_file(root, path)
        for path in (controller_path, wrapper_path, route_path, profile_path)
    ):
        return ["pilot route contract sources are missing or unsafe"]
    controller_ast, controller_errors = _parse_powershell_ast(controller_path)
    if controller_ast is None:
        return controller_errors
    wrapper_ast, wrapper_errors = _parse_powershell_ast(wrapper_path)
    if wrapper_ast is None:
        return wrapper_errors
    route_ast, route_errors = _parse_powershell_ast(route_path)
    if route_ast is None:
        return route_errors
    profile_ast, profile_errors = _parse_powershell_ast(profile_path)
    if profile_ast is None:
        return profile_errors
    if _has_retired_route_symbol_reference(controller_ast):
        return ["pilot evaluator must not define, alias, or mutate the retired route function"]
    if _has_route_case_mutation(controller_ast):
        return ["pilot evaluator must not mutate the fixed route case input"]
    if _has_route_state_unsafe_construct(
        controller_ast,
        PILOT_CONTROLLER_DOT_SOURCES,
        permits_canonical_route_initialization=False,
    ):
        return ["pilot evaluator route-state AST contains an unsafe mutation or dynamic invocation"]
    if _has_route_state_unsafe_construct(
        wrapper_ast,
        PILOT_WRAPPER_DOT_SOURCES,
        permits_canonical_route_initialization=False,
    ):
        return ["pilot wrapper route-state AST contains an unsafe mutation or dynamic invocation"]
    if _has_route_state_unsafe_construct(
        route_ast,
        frozenset(),
        permits_canonical_route_initialization=True,
    ):
        return ["pilot route module AST contains an unsafe mutation or dynamic invocation"]
    if _has_route_state_unsafe_construct(
        profile_ast,
        frozenset(),
        permits_canonical_route_initialization=False,
    ):
        return ["pilot role-profile module AST contains an unsafe mutation or dynamic invocation"]
    variables = controller_ast.get("variables")
    if not isinstance(variables, list) or any(not isinstance(variable, str) for variable in variables):
        return ["pilot evaluator route AST variables are malformed"]
    if any(_normalize_powershell_ast_text(variable).casefold() == "$expectedroute" for variable in variables):
        return ["pilot evaluator must not use a mutable expected-route bridge"]
    commands = _ast_collection(controller_ast, "commands")
    if commands is None:
        return ["pilot evaluator route AST commands are malformed"]
    python_validation_commands = [
        command
        for command in commands
        if command.get("invocation_operator") == "Ampersand"
        and _ast_element_matches(
            command["elements"][0] if isinstance(command.get("elements"), list) and command["elements"] else None,
            "VariableExpressionAst",
            "$PilotPythonExecutable",
        )
    ]
    if len(python_validation_commands) != 1:
        return ["pilot evaluator must run static validation through exactly one trusted Python invocation"]
    python_validation_signature = _ast_command_signature(python_validation_commands[0])
    if python_validation_signature is None or python_validation_signature[:3] != (
        ("VariableExpressionAst", "$PilotPythonExecutable"),
        ("CommandParameterAst", "-I"),
        ("ParenExpressionAst", "(Join-Path $Root 'scripts\\validate_orchestration.py')"),
    ):
        return ["pilot evaluator must isolate static validation from script-directory Python imports"]
    wrapper_commands = [
        command
        for command in commands
        if isinstance(command.get("elements"), list)
        and _ast_element_matches(
            command["elements"][0] if command["elements"] else None,
            "ParenExpressionAst",
            PILOT_WRAPPER_PATH_EXPRESSION_EXPECTED,
        )
    ]
    if len(wrapper_commands) != 1:
        return ["pilot evaluator must dispatch through exactly one immutable wrapper invocation"]
    wrapper_route = _ast_command_parameter(wrapper_commands[0], "-Route")
    if not _ast_element_matches(
        wrapper_route,
        "ParenExpressionAst",
        PILOT_WRAPPER_ROUTE_EXPRESSION_EXPECTED,
    ):
        return ["pilot evaluator wrapper route is not bound to the immutable inline route contract"]
    telemetry_commands = [
        command
        for command in commands
        if isinstance(command.get("elements"), list)
        and _ast_element_matches(
            command["elements"][0] if command["elements"] else None,
            "StringConstantExpressionAst",
            "Test-PilotRouteTelemetry",
        )
    ]
    if len(telemetry_commands) != 1:
        return ["pilot evaluator must validate exactly one immutable route telemetry command"]
    telemetry_route = _ast_command_parameter(telemetry_commands[0], "-ExpectedRoute")
    if not _ast_element_matches(
        telemetry_route,
        "ArrayExpressionAst",
        PILOT_ROUTE_SWITCH_EXPECTED,
    ):
        return ["pilot evaluator telemetry route is not bound to the immutable inline route contract"]
    if not _has_exact_route_function_contract(route_ast):
        return ["pilot wrapper base-route behavior differs from the immutable contract"]
    return []


def validate_agents(root: Path, role_profile: str | None = None) -> list[str]:
    errors: list[str] = []
    config, config_errors = _load_toml(root / ".codex" / "config.toml")
    errors.extend(config_errors)
    for keys, expected in PROJECT_EXPECTED.items():
        actual = _read_nested(config, keys)
        if actual != expected:
            errors.append(f"config {'.'.join(keys)} must be {expected!r}, got {actual!r}")

    for name, expected_fields in AGENT_EXPECTED.items():
        agent, agent_errors = _load_toml(root / ".codex" / "agents" / f"{name}.toml")
        errors.extend(agent_errors)
        if agent.get("name") != name:
            errors.append(f"{name} name must be {name!r}")
        for field, expected in expected_fields.items():
            actual = agent.get(field)
            if actual != expected:
                if name == "worker" and field == "sandbox_mode":
                    errors.append(f"{name} {field} must be {expected}")
                else:
                    errors.append(f"{name} {field} must be {expected}, got {actual!r}")
        if not isinstance(agent.get("description"), str) or not agent.get("description", "").strip():
            errors.append(f"{name} description must be non-empty")
        if not isinstance(agent.get("developer_instructions"), str) or not agent.get("developer_instructions", "").strip():
            errors.append(f"{name} developer_instructions must be non-empty")

    if (root / ".codex" / "hooks.json").exists():
        errors.append(".codex/hooks.json is excluded from the first pilot")
    if (root / "AGENTS.md").exists() or (root / "AGENTS.override.md").exists():
        errors.append("AGENTS.md files are excluded from the first pilot")
    if role_profile is not None:
        errors.extend(validate_role_profile(root, role_profile))
    return errors


def validate_skill(root: Path) -> list[str]:
    path = root / ".agents" / "skills" / "codex-orchestrator" / "SKILL.md"
    if not path.is_file():
        return [f"missing file: {path.as_posix()}"]
    text = path.read_text(encoding="utf-8")
    errors: list[str] = []
    for marker in SKILL_MARKERS:
        if marker not in text:
            label = marker.split(":", 1)[-1].strip() if marker.startswith("name:") else marker
            errors.append(f"skill must mention {label}")
    return errors


def validate(root: Path, scope: str, role_profile: str | None = None) -> list[str]:
    errors: list[str] = []
    if scope in {"agents", "all"}:
        errors.extend(validate_agents(root, role_profile))
    if scope in {"skill", "all"}:
        errors.extend(validate_skill(root))
    if scope == "all":
        errors.extend(validate_pilot_route_contract(root))
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate the Codex orchestration pilot contract.")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--scope", choices=("agents", "skill", "all"), default="all")
    parser.add_argument("--role-profile", default="default")
    args = parser.parse_args()
    errors = validate(args.root.resolve(), args.scope, args.role_profile)
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    print(f"OK: orchestration {args.scope} contract is valid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
