[CmdletBinding()]
param(
    [ValidateSet('baseline', 'orchestrated', 'all')]
    [string]$Mode = 'all',
    [object]$Cases = (1..8),
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')]
    [string]$RunId = '',
    [ValidateSet('none', 'smoke', 'full')]
    [string]$Gate = 'none',
    [string]$RoleProfile = 'default',
    [string]$SmokeRunId = ''
)

$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$PromptDir = Join-Path $Root 'tests\pilot-prompts'
$FixtureDir = Join-Path $Root 'tests\pilot-fixtures'
$ResultRoot = Join-Path $Root 'work\pilot-results'
$WorkspaceRoot = Join-Path $Root 'work\pilot-workspaces'
$PreDispatchArtifactRoot = Join-Path $Root 'work\pilot-preflight-results'
$FailureArtifactRoot = Join-Path $Root 'work\pilot-failure-results'
. (Join-Path $PSScriptRoot 'PilotEvaluation.Common.ps1')
. (Join-Path $PSScriptRoot 'CodexOrchestration.Common.ps1')
. (Join-Path $PSScriptRoot 'PilotEvaluation.SafeIO.ps1')
. (Join-Path $PSScriptRoot 'PilotEvaluation.Profiles.ps1')
. (Join-Path $PSScriptRoot 'PilotEvaluation.RunRoots.ps1')
. (Join-Path $PSScriptRoot 'PilotEvaluation.RolloutIO.ps1')
. (Join-Path $PSScriptRoot 'PilotEvaluation.RolloutValidation.ps1')
. (Join-Path $PSScriptRoot 'PilotEvaluation.RouteValidation.ps1')
. (Join-Path $PSScriptRoot 'PilotEvaluation.StaticValidation.ps1')
. (Join-Path $PSScriptRoot 'PilotEvaluation.Cases.ps1')
. (Join-Path $PSScriptRoot 'PilotEvaluation.ProcessEvidence.ps1')
. (Join-Path $PSScriptRoot 'PilotEvaluation.CommandEvidence.ps1')
. (Join-Path $PSScriptRoot 'PilotEvaluation.CacheEvidence.ps1')
. (Join-Path $PSScriptRoot 'PilotEvaluation.Acceptance.ps1')
. (Join-Path $PSScriptRoot 'PilotEvaluation.Execution.ps1')

if ([string]::IsNullOrWhiteSpace($RunId)) {
    $RunId = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + ([guid]::NewGuid().ToString('N').Substring(0, 8))
}

$CaseNumbers = @()
$SourceBefore = [pscustomobject]@{ dirty = $true; commit_sha = '' }
$RequestedProfile = $null
$RequestedProfileEvidence = $null
$RequestedProfileTupleJson = ''
try {
    $SourceBefore = Get-PilotSourceState -Root $Root
    $CaseNumbers = @(Get-CaseNumbers -Values $Cases)
    $RequestedProfile = Resolve-PilotRoleProfile -Root $Root -RoleProfile $RoleProfile
    $RequestedProfileEvidence = Get-PilotAcceptanceRoleProfileEvidence `
        -ProfileRoot $Root `
        -ResolvedPilotRoleProfile $RequestedProfile
    if (-not $RequestedProfileEvidence.valid) {
        throw 'Resolved pilot role profile evidence is invalid.'
    }
    $RequestedProfileTupleJson = Get-PilotAcceptanceProfileTupleJson -ProfileEvidence $RequestedProfileEvidence
    if ($Mode -eq 'baseline' -and $RequestedProfile.name -cne 'default') {
        throw 'A non-default pilot role profile cannot be used with baseline dispatch.'
    }
    if ($CaseNumbers -contains 1) {
        Assert-CaseOneBoundaries
    }
    if ($SourceBefore.dirty) {
        throw 'Source worktree must be clean before pilot evaluation.'
    }
    Assert-PilotPreDispatchGate `
        -Gate $Gate `
        -Mode $Mode `
        -Cases $CaseNumbers `
        -CommitSha $SourceBefore.commit_sha `
        -ProfileRoot $Root `
        -PilotResultsRoot $ResultRoot `
        -ResolvedPilotRoleProfile $RequestedProfile `
        -SmokeRunId $SmokeRunId
    $PilotPythonExecutable = Get-PilotPythonExecutable -Workspace $Root
    Push-Location -LiteralPath $Root
    try {
        & $PilotPythonExecutable -I (Join-Path $Root 'scripts\validate_orchestration.py') --root $Root --scope all --role-profile $RoleProfile
        if ($LASTEXITCODE -ne 0) {
            throw 'Static orchestration contract validation failed.'
        }
    }
    finally {
        Pop-Location
    }
}
catch {
    $Reason = $_.Exception.Message
    $AcceptancePath = Write-PilotFailureAcceptanceArtifact `
        -ArtifactRoots @($PreDispatchArtifactRoot, $FailureArtifactRoot) `
        -RunId $RunId `
        -Gate $Gate `
        -Mode $Mode `
        -Cases $CaseNumbers `
        -CommitSha ([string]$SourceBefore.commit_sha) `
        -SourceDirtyBefore ([bool]$SourceBefore.dirty) `
        -SourceDirtyAfter ([bool]$SourceBefore.dirty) `
        -Reason $Reason `
        -ProfileRoot $Root `
        -PilotResultsRoot $ResultRoot `
        -SmokeRunId $SmokeRunId
    Write-Host "Pilot acceptance: $AcceptancePath"
    [Console]::Error.WriteLine("Pilot pre-dispatch failed: $Reason")
    exit 1
}
$DispatchStarted = $false
$RunDirectory = ''
$WorkspaceRunDirectory = ''
$SummaryPath = ''
$PhaseDiagnosticsPath = ''
$Rows = [System.Collections.Generic.List[object]]::new()
$HasFailures = $false
$CloneSafetyOk = $false
$ManifestSafetyOk = $false
$SourceAfter = $SourceBefore
try {
$RunRoots = New-PilotEvaluationRunRoots `
    -ArtifactRoot $ResultRoot `
    -WorkspaceRoot $WorkspaceRoot `
    -Identifier $RunId
$RunDirectory = [string]$RunRoots.artifacts
$WorkspaceRunDirectory = [string]$RunRoots.workspaces
$PhaseDiagnosticsPath = Join-Path $RunDirectory 'phase-diagnostics.log'
Assert-PilotSafeCandidateFile -Root $RunDirectory -Path $PhaseDiagnosticsPath
New-Item -ItemType File -Path $PhaseDiagnosticsPath | Out-Null
$CodexHome = [Environment]::GetEnvironmentVariable('CODEX_HOME', 'Process')
if ([string]::IsNullOrWhiteSpace($CodexHome)) {
    $CodexHome = Join-Path $HOME '.codex'
}
$SessionRoot = Join-Path $CodexHome 'sessions'
$Modes = if ($Mode -eq 'all') { @('baseline', 'orchestrated') } else { @($Mode) }
$PilotCodexExecutable = if ($Modes -contains 'baseline') {
    Resolve-CodexTrustedExecutable -Workspace $Root
}
else {
    ''
}
$Separator = [Environment]::NewLine

foreach ($CurrentMode in $Modes) {
    foreach ($Case in $CaseNumbers) {
        $CasePrefix = '{0:D2}-' -f $Case
        $PromptFile = @(Get-ChildItem -LiteralPath $PromptDir -Filter "$CasePrefix*.txt" -File)
        if ($PromptFile.Count -ne 1) {
            throw "Expected one prompt for case $Case, found $($PromptFile.Count)."
        }
        $CaseName = [System.IO.Path]::GetFileNameWithoutExtension($PromptFile[0].Name)
        $CaseDirectory = Get-PilotFreshChildPath -Root $RunDirectory -Identifier "$CurrentMode-$CaseName"
        $Workspace = Get-PilotFreshChildPath -Root $WorkspaceRunDirectory -Identifier "$CurrentMode-$CaseName"
        New-IsolatedWorkspace -Destination $Workspace -OwnedRoot $WorkspaceRunDirectory
        Initialize-PilotCaseFixture -Case $Case -Workspace $Workspace
        $ResolvedCloneProfile = if ($CurrentMode -eq 'orchestrated') {
            Resolve-PilotRoleProfile -Root $Workspace -RoleProfile $RoleProfile
        }
        else {
            $null
        }
        $EventsPath = Join-Path $CaseDirectory 'events.jsonl'
        $DiagnosticsPath = Join-Path $CaseDirectory 'diagnostics.log'
        $RawDiagnosticsPath = if ($CurrentMode -eq 'baseline') {
            Join-Path $CaseDirectory 'diagnostics.raw'
        }
        else {
            Join-Path $RunDirectory "$CurrentMode-$CaseName.diagnostics.raw"
        }
        $FinalPath = Join-Path $CaseDirectory 'final.txt'
        $TelemetryPath = Join-Path $CaseDirectory 'dispatches.jsonl'
        $RouteSummaryPath = Join-Path $CaseDirectory 'route-summary.json'
        $TaskPrompt = Get-Content -Raw -Encoding UTF8 -LiteralPath $PromptFile[0].FullName
        if ($Case -ge 3) {
            $TaskPrompt = Add-PilotPythonExecutableInstruction `
                -TaskPrompt $TaskPrompt `
                -PythonExecutable $PilotPythonExecutable
            $TaskPrompt = Add-PilotArtifactCollectionInstruction -TaskPrompt $TaskPrompt
        }
        $RecoveryCount = 0
        $WrapperSuccess = $false
        $RouteLabel = 'direct'
        $Stopwatch = [System.Diagnostics.Stopwatch]::StartNew()
        $PreviousErrorActionPreference = $ErrorActionPreference
        if ($CurrentMode -eq 'baseline') {
            $CaseDirectory = New-PilotFreshDirectory -Root $RunDirectory -Identifier "$CurrentMode-$CaseName"
            foreach ($ArtifactPath in @($EventsPath, $DiagnosticsPath, $RawDiagnosticsPath, $FinalPath, $TelemetryPath, $RouteSummaryPath)) {
                Assert-PilotSafeCandidateFile -Root $RunDirectory -Path $ArtifactPath
            }
            New-Item -ItemType File -Path $DiagnosticsPath | Out-Null
            $FullPrompt = "Do not spawn or use subagents. Complete this task directly as a single Sol agent.$Separator$Separator$TaskPrompt"
            $ExtraArgs = @('--sandbox', 'workspace-write', '--model', 'gpt-5.6-sol', '-c', 'model_reasoning_effort="high"')
            try {
                $ErrorActionPreference = 'Continue'
                $DispatchStarted = $true
                Add-PilotPhaseDiagnostic `
                    -ArtifactRoot $RunDirectory `
                    -Path $PhaseDiagnosticsPath `
                    -Mode $CurrentMode `
                    -CaseName $CaseName `
                    -Route $RouteLabel `
                    -Phase 'child-invocation-start' `
                    -ElapsedMilliseconds $Stopwatch.Elapsed.TotalMilliseconds
                $FullPrompt |
                    & $PilotCodexExecutable exec --cd $Workspace --skip-git-repo-check --json --output-last-message $FinalPath @ExtraArgs '-' 2> $RawDiagnosticsPath |
                    Set-Content -Encoding UTF8 -LiteralPath $EventsPath
                $ExitCode = $LASTEXITCODE
            }
            finally {
                $ErrorActionPreference = $PreviousErrorActionPreference
            }
            Add-PilotPhaseDiagnostic `
                -ArtifactRoot $RunDirectory `
                -Path $PhaseDiagnosticsPath `
                -Mode $CurrentMode `
                -CaseName $CaseName `
                -Route $RouteLabel `
                -Phase 'child-invocation-complete' `
                -ElapsedMilliseconds $Stopwatch.Elapsed.TotalMilliseconds `
                -ExitCode ([string]$ExitCode)
            New-Item -ItemType File -Force -Path $TelemetryPath | Out-Null
        }
        else {
            $RouteLabel = (@(
                switch ($Case) {
                    1 { @('runner') }
                    2 { @('runner') }
                    3 { @('worker', 'reviewer') }
                    4 { @('worker', 'reviewer') }
                    5 { @('worker', 'reviewer') }
                    6 { @('worker', 'reviewer') }
                    7 { @('deep-reasoner', 'worker', 'reviewer') }
                    8 { @('deep-reasoner', 'worker', 'reviewer') }
                    default { throw "Pilot case route is not allowlisted: $Case" }
                }
            ) -join ',')
            Assert-PilotSafeCandidateFile -Root $RunDirectory -Path $RawDiagnosticsPath
            try {
                $ErrorActionPreference = 'Continue'
                $DispatchStarted = $true
                Add-PilotPhaseDiagnostic `
                    -ArtifactRoot $RunDirectory `
                    -Path $PhaseDiagnosticsPath `
                    -Mode $CurrentMode `
                    -CaseName $CaseName `
                    -Route $RouteLabel `
                    -Phase 'child-invocation-start' `
                    -ElapsedMilliseconds $Stopwatch.Elapsed.TotalMilliseconds
                & (Join-Path $Workspace 'scripts\Invoke-CodexOrchestration.ps1') `
                    -Workspace $Workspace `
                    -Route (@(
                        switch ($Case) {
                            1 { @('runner') }
                            2 { @('runner') }
                            3 { @('worker', 'reviewer') }
                            4 { @('worker', 'reviewer') }
                            5 { @('worker', 'reviewer') }
                            6 { @('worker', 'reviewer') }
                            7 { @('deep-reasoner', 'worker', 'reviewer') }
                            8 { @('deep-reasoner', 'worker', 'reviewer') }
                            default { throw "Pilot case route is not allowlisted: $Case" }
                        }
                    ) -join ',') `
                    -TaskPrompt $TaskPrompt `
                    -ResolvedPilotRoleProfile $ResolvedCloneProfile `
                    -OutputDirectory $CaseDirectory 2> $RawDiagnosticsPath | Out-Null
                $WrapperExitCode = $LASTEXITCODE
            }
            finally {
                $ErrorActionPreference = $PreviousErrorActionPreference
            }
            Add-PilotPhaseDiagnostic `
                -ArtifactRoot $RunDirectory `
                -Path $PhaseDiagnosticsPath `
                -Mode $CurrentMode `
                -CaseName $CaseName `
                -Route $RouteLabel `
                -Phase 'child-invocation-complete' `
                -ElapsedMilliseconds $Stopwatch.Elapsed.TotalMilliseconds `
                -ExitCode ([string]$WrapperExitCode)
            if (-not (Test-PilotSafeExistingDirectory -Path $CaseDirectory)) {
                throw "Controller artifact directory is unsafe after wrapper execution: $CaseDirectory"
            }
            $TelemetryResult = Test-PilotRouteTelemetry `
                -SummaryPath $RouteSummaryPath `
                -DispatchPath $TelemetryPath `
                -ExpectedRoute @(
                    switch ($Case) {
                        1 { @('runner') }
                        2 { @('runner') }
                        3 { @('worker', 'reviewer') }
                        4 { @('worker', 'reviewer') }
                        5 { @('worker', 'reviewer') }
                        6 { @('worker', 'reviewer') }
                        7 { @('deep-reasoner', 'worker', 'reviewer') }
                        8 { @('deep-reasoner', 'worker', 'reviewer') }
                        default { throw "Pilot case route is not allowlisted: $Case" }
                    }
                ) `
                -ResolvedPilotRoleProfile $ResolvedCloneProfile `
                -ProfileRoot $Workspace `
                -ExpectedArtifacts @{
                    events = $EventsPath
                    diagnostics = $DiagnosticsPath
                    final = $FinalPath
                    dispatches = $TelemetryPath
                    route_summary = $RouteSummaryPath
                } `
                -SessionRoot $SessionRoot `
                -DiagnosticsPath $DiagnosticsPath
            $RecoveryCount = [int]$TelemetryResult.recovery_count
            $WrapperSuccess = $WrapperExitCode -eq 0 -and
                $TelemetryResult.valid -and $TelemetryResult.success
            $ExitCode = if ($WrapperExitCode -ne 0) { $WrapperExitCode } elseif ($WrapperSuccess) { 0 } else { 1 }
        }
        $Stopwatch.Stop()
        if (Test-Path -LiteralPath $RawDiagnosticsPath) {
            Assert-PilotSafeCandidateFile -Root $RunDirectory -Path $RawDiagnosticsPath
            Assert-PilotSafeCandidateFile -Root $RunDirectory -Path $DiagnosticsPath
            Get-Content -LiteralPath $RawDiagnosticsPath | Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath
            Remove-Item -LiteralPath $RawDiagnosticsPath -Force
        }
        foreach ($ArtifactPath in @($EventsPath, $FinalPath, $TelemetryPath)) {
            Assert-PilotSafeCandidateFile -Root $RunDirectory -Path $ArtifactPath
            if (-not (Test-Path -LiteralPath $ArtifactPath -PathType Leaf)) {
                New-Item -ItemType File -Path $ArtifactPath | Out-Null
            }
        }
        Add-PilotPhaseDiagnostic `
            -ArtifactRoot $RunDirectory `
            -Path $PhaseDiagnosticsPath `
            -Mode $CurrentMode `
            -CaseName $CaseName `
            -Route $RouteLabel `
            -Phase 'validation-start' `
            -ElapsedMilliseconds $Stopwatch.Elapsed.TotalMilliseconds `
            -ExitCode ([string]$ExitCode)
        $EventResult = Test-EventStream `
            -EventsPath $EventsPath `
            -DiagnosticsPath $DiagnosticsPath `
            -AllowMissingTerminalThreadId ([bool](
                $CurrentMode -eq 'baseline' -or
                ($CurrentMode -eq 'orchestrated' -and $WrapperSuccess)
            )) `
            -RequireExactlyOneRole ([bool]($CurrentMode -eq 'baseline'))
        $FinalValid = Test-FinalResponse -FinalPath $FinalPath
        $TelemetryValid = $CurrentMode -eq 'baseline' -or
            ($WrapperSuccess -and (Get-Item -LiteralPath $TelemetryPath).Length -gt 0)
        $CaseValid = Test-PilotCase `
            -Case $Case `
            -Workspace $Workspace `
            -PilotPythonExecutable $PilotPythonExecutable `
            -FinalPath $FinalPath `
            -EventsPath $EventsPath `
            -FixtureDirectory $FixtureDir `
            -DiagnosticsPath $DiagnosticsPath
        Add-PilotPhaseDiagnostic `
            -ArtifactRoot $RunDirectory `
            -Path $PhaseDiagnosticsPath `
            -Mode $CurrentMode `
            -CaseName $CaseName `
            -Route $RouteLabel `
            -Phase 'validation-complete' `
            -ElapsedMilliseconds $Stopwatch.Elapsed.TotalMilliseconds `
            -ExitCode ([string]$ExitCode) `
            -EventCount ([int]$EventResult.event_count)
        $RowFailed = $ExitCode -ne 0 -or -not $EventResult.valid -or -not $FinalValid -or
            -not $TelemetryValid -or -not $CaseValid
        if ($RowFailed) {
            $HasFailures = $true
        }
        $Rows.Add([pscustomobject]@{
            run_id = $RunId
            mode = $CurrentMode
            case = $CaseName
            exit_code = $ExitCode
            elapsed_seconds = $Stopwatch.Elapsed.TotalSeconds.ToString('R', [System.Globalization.CultureInfo]::InvariantCulture)
            event_validation_ok = [bool]$EventResult.valid
            final_validation_ok = [bool]$FinalValid
            telemetry_validation_ok = [bool]$TelemetryValid
            case_validation_ok = [bool]$CaseValid
            recovery_count = $RecoveryCount
            events = $EventsPath
            diagnostics = $DiagnosticsPath
            final = $FinalPath
            telemetry = $TelemetryPath
            workspace = $Workspace
            orchestrated_profile_name = if ($CurrentMode -eq 'orchestrated') { $RequestedProfileEvidence.name } else { '' }
            orchestrated_profile_sha256 = if ($CurrentMode -eq 'orchestrated') { $RequestedProfileEvidence.sha256 } else { '' }
            orchestrated_profile_tuples = if ($CurrentMode -eq 'orchestrated') { $RequestedProfileTupleJson } else { '' }
            baseline_model = if ($CurrentMode -eq 'baseline') { 'gpt-5.6-sol' } else { '' }
            baseline_reasoning_effort = if ($CurrentMode -eq 'baseline') { 'high' } else { '' }
            baseline_sandbox = if ($CurrentMode -eq 'baseline') { 'workspace-write' } else { '' }
            baseline_profile_override = if ($CurrentMode -eq 'baseline') { $false } else { '' }
        })
    }
}

$SummaryStopwatch = [System.Diagnostics.Stopwatch]::StartNew()
Add-PilotPhaseDiagnostic `
    -ArtifactRoot $RunDirectory `
    -Path $PhaseDiagnosticsPath `
    -Mode $Mode `
    -CaseName 'all' `
    -Route 'all' `
    -Phase 'summary-start' `
    -ElapsedMilliseconds $SummaryStopwatch.Elapsed.TotalMilliseconds
$SummaryPath = Join-Path $RunDirectory 'summary.csv'
Assert-PilotSafeCandidateFile -Root $RunDirectory -Path $SummaryPath
$Rows | Export-Csv -NoTypeInformation -Encoding UTF8 -LiteralPath $SummaryPath
$SourceAfter = Get-PilotSourceState -Root $Root
$CloneSafetyOk = Test-PilotCloneSafetyEvidence `
    -Workspaces @($Rows | ForEach-Object { [string]$_.workspace }) `
    -CommitSha $SourceBefore.commit_sha
$ManifestSafetyOk = Test-PilotManifestSafetyEvidence `
    -Workspaces @($Rows | ForEach-Object { [string]$_.workspace })
$AcceptanceResult = Invoke-PilotAcceptance `
    -Rows @($Rows) `
    -Gate $Gate `
    -Mode $Mode `
    -Cases $CaseNumbers `
    -CommitSha $SourceBefore.commit_sha `
    -SummaryPath $SummaryPath `
    -SourceDirtyBefore $SourceBefore.dirty `
    -SourceDirtyAfter $SourceAfter.dirty `
    -CloneSafetyOk $CloneSafetyOk `
    -ManifestSafetyOk $ManifestSafetyOk `
    -ProfileRoot $Root `
    -PilotResultsRoot $ResultRoot `
    -ResolvedPilotRoleProfile $RequestedProfile `
    -SmokeRunId $SmokeRunId
$AcceptancePath = Join-Path $RunDirectory 'acceptance.json'
Assert-PilotSafeCandidateFile -Root $RunDirectory -Path $AcceptancePath
Write-PilotAcceptanceArtifact -Result $AcceptanceResult -Path $AcceptancePath
$SummaryStopwatch.Stop()
Add-PilotPhaseDiagnostic `
    -ArtifactRoot $RunDirectory `
    -Path $PhaseDiagnosticsPath `
    -Mode $Mode `
    -CaseName 'all' `
    -Route 'all' `
    -Phase 'summary-complete' `
    -ElapsedMilliseconds $SummaryStopwatch.Elapsed.TotalMilliseconds `
    -EventCount $Rows.Count
Write-Host "Pilot results: $SummaryPath"
Write-Host "Pilot acceptance: $AcceptancePath"
if ($HasFailures -or ($Gate -ne 'none' -and $AcceptanceResult.status -cne 'passed')) {
    exit 1
}
}
catch {
    $Reason = $_.Exception.Message
    try {
        $SourceAfter = Get-PilotSourceState -Root $Root
    }
    catch {
        $SourceAfter = $SourceBefore
    }
    $Stage = if ($DispatchStarted) { 'post-dispatch' } else { 'pre-dispatch' }
    $AcceptancePath = Write-PilotFailureAcceptanceArtifact `
        -ArtifactRoots @($PreDispatchArtifactRoot, $FailureArtifactRoot) `
        -RunId $RunId `
        -Gate $Gate `
        -Mode $Mode `
        -Cases $CaseNumbers `
        -CommitSha ([string]$SourceBefore.commit_sha) `
        -SourceDirtyBefore ([bool]$SourceBefore.dirty) `
        -SourceDirtyAfter ([bool]$SourceAfter.dirty) `
        -Reason $Reason `
        -Stage $Stage `
        -Rows @($Rows) `
        -SummaryPath $SummaryPath `
        -CloneSafetyOk $CloneSafetyOk `
        -ManifestSafetyOk $ManifestSafetyOk `
        -ProfileRoot $Root `
        -PilotResultsRoot $ResultRoot `
        -ResolvedPilotRoleProfile $RequestedProfile `
        -SmokeRunId $SmokeRunId
    Write-Host "Pilot acceptance: $AcceptancePath"
    [Console]::Error.WriteLine("Pilot evaluation failed: $Reason")
    exit 1
}
