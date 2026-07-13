. (Join-Path $PSScriptRoot 'CodexOrchestration.Common.ps1')
$script:CodexProtectedEnvironmentNames = @(
    'CODEX_INTERNAL_ORIGINATOR_OVERRIDE',
    'CODEX_THREAD_ID',
    'CODEX_PERMISSION_PROFILE'
)

function Invoke-CodexRoleSession {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$Workspace,
        [Parameter(Mandatory = $true)][string]$Role,
        [Parameter(Mandatory = $true)][string]$TaskPrompt,
        [string]$UpstreamContext = '',
        [Parameter(Mandatory = $true)][string]$OutputDirectory,
        [string]$OutputSchema = '',
        [AllowNull()][pscustomobject]$RoleContract = $null
    )

    $Contract = Resolve-CodexRoleContract -Workspace $Workspace -Role $Role -Snapshot $RoleContract
    $WorkspacePath = Assert-CodexSafeExistingDirectory -Path $Workspace -Label 'Workspace'
    $CodexExecutable = Resolve-CodexTrustedExecutable -Workspace $WorkspacePath

    $SchemaPath = ''
    if (-not [string]::IsNullOrWhiteSpace($OutputSchema)) {
        if (Test-CodexPathTraversal -Path $OutputSchema) {
            throw "Output schema path must not contain parent traversal: $OutputSchema"
        }
        $SchemaPath = Get-CodexContainedPath -Root $WorkspacePath -Child $OutputSchema -Label 'Output schema'
        if (-not (Test-CodexPathEntryExists -Path $SchemaPath)) {
            throw "Output schema is missing: $SchemaPath"
        }
        $SchemaPath = Assert-CodexSafeRegularFile -Path $SchemaPath -Label 'Output schema'
    }

    $OutputPath = New-CodexControllerArtifactDirectory -Workspace $WorkspacePath -OutputDirectory $OutputDirectory
    $EventsPath = Get-CodexFreshArtifactFilePath -ArtifactRoot $OutputPath -Name 'events.jsonl' -Label 'Events'
    $DiagnosticsPath = New-CodexControllerArtifactFile -ArtifactRoot $OutputPath -Name 'diagnostics.log' -Label 'Diagnostics'
    $RawDiagnosticsPath = Get-CodexFreshArtifactFilePath -ArtifactRoot $OutputPath -Name 'diagnostics.raw' -Label 'Raw diagnostics'
    $FinalPath = Get-CodexFreshArtifactFilePath -ArtifactRoot $OutputPath -Name 'final.txt' -Label 'Final response'

    $Context = $UpstreamContext
    if ([string]::IsNullOrWhiteSpace($Context)) {
        $Context = 'None.'
    }
    $Separator = [Environment]::NewLine
    $Prompt = @(
        'Do not spawn or use subagents. Act only as the requested role.'
        $Contract.developer_instructions
        ''
        'Original task:'
        $TaskPrompt
        ''
        'Upstream context:'
        $Context
    ) -join $Separator

    $CodexHome = [Environment]::GetEnvironmentVariable('CODEX_HOME', 'Process')
    if ([string]::IsNullOrWhiteSpace($CodexHome)) {
        $CodexHome = Join-Path $HOME '.codex'
    }
    $SessionRoot = Join-Path $CodexHome 'sessions'
    $SessionRoot = Assert-CodexExternalSessionRoot -Workspace $WorkspacePath -SessionRoot $SessionRoot
    $FilesBefore = @{}
    foreach ($Path in Get-CodexSessionFiles -Workspace $WorkspacePath -SessionRoot $SessionRoot) {
        $FilesBefore[$Path] = $true
    }

    $CodexArguments = @(
        'exec',
        '--cd', $WorkspacePath,
        '--skip-git-repo-check',
        '--json',
        '--strict-config',
        '--color', 'never',
        '--model', $Contract.model,
        '--sandbox', $Contract.sandbox,
        '-c', ('model_reasoning_effort="' + $Contract.reasoning_effort + '"')
    )
    if (-not [string]::IsNullOrWhiteSpace($SchemaPath)) {
        $CodexArguments += @('--output-schema', $SchemaPath)
    }
    $CodexArguments += @('--output-last-message', $FinalPath, '-')

    $EnvironmentState = @{}
    foreach ($Name in $script:CodexProtectedEnvironmentNames) {
        $EnvironmentState[$Name] = [pscustomobject]@{
            present = Test-Path -LiteralPath ("Env:$Name")
            value = [Environment]::GetEnvironmentVariable($Name, 'Process')
        }
    }
    $ExitCode = -1
    try {
        foreach ($Name in $script:CodexProtectedEnvironmentNames) {
            [Environment]::SetEnvironmentVariable($Name, $null, 'Process')
        }
        $PreviousErrorActionPreference = $ErrorActionPreference
        $PreviousOutputEncoding = $global:OutputEncoding
        try {
            $ErrorActionPreference = 'Continue'
            $Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
            $global:OutputEncoding = $Utf8NoBom
            $EventStream = [System.IO.File]::Open(
                $EventsPath,
                [System.IO.FileMode]::CreateNew,
                [System.IO.FileAccess]::Write,
                [System.IO.FileShare]::Read
            )
            $EventWriter = [System.IO.StreamWriter]::new($EventStream, $Utf8NoBom)
            try {
                $Prompt |
                    & $CodexExecutable @CodexArguments 2> $RawDiagnosticsPath |
                    ForEach-Object { $EventWriter.WriteLine([string]$_) }
                $ExitCode = $LASTEXITCODE
            }
            finally {
                $EventWriter.Dispose()
            }
        }
        finally {
            $ErrorActionPreference = $PreviousErrorActionPreference
            $global:OutputEncoding = $PreviousOutputEncoding
        }
    }
    finally {
        foreach ($Name in $script:CodexProtectedEnvironmentNames) {
            if ($EnvironmentState[$Name].present) {
                [Environment]::SetEnvironmentVariable($Name, $EnvironmentState[$Name].value, 'Process')
            }
            else {
                [Environment]::SetEnvironmentVariable($Name, $null, 'Process')
            }
        }
    }

    if (Test-CodexPathEntryExists -Path $RawDiagnosticsPath) {
        $SafeRawDiagnosticsPath = Assert-CodexSafeRegularFile -Path $RawDiagnosticsPath -Label 'Raw diagnostics'
        $SafeDiagnosticsPath = Assert-CodexSafeRegularFile -Path $DiagnosticsPath -Label 'Diagnostics'
        $RawDiagnostics = [System.IO.File]::ReadAllText($SafeRawDiagnosticsPath)
        [System.IO.File]::WriteAllText($SafeDiagnosticsPath, $RawDiagnostics, [System.Text.UTF8Encoding]::new($false))
        Remove-Item -LiteralPath $SafeRawDiagnosticsPath -Force -ErrorAction Stop
    }

    $EventValid = $false
    $ThreadId = ''
    if (-not (Test-CodexPathEntryExists -Path $EventsPath)) {
        Add-CodexDiagnostic -Path $DiagnosticsPath -Message 'Codex emitted no JSON event artifact.'
    }
    else {
        $EventResult = Test-CodexEventStream -EventsPath $EventsPath -DiagnosticsPath $DiagnosticsPath
        $EventValid = [bool]$EventResult.valid
        $ThreadId = [string]$EventResult.thread_id
    }

    $FinalValid = $false
    if (Test-CodexPathEntryExists -Path $FinalPath) {
        $SafeFinalPath = Assert-CodexSafeRegularFile -Path $FinalPath -Label 'Final response'
        $FinalContent = Get-Content -Raw -Encoding UTF8 -LiteralPath $SafeFinalPath
        $FinalValid = -not [string]::IsNullOrWhiteSpace($FinalContent)
    }
    if (-not $FinalValid) {
        Add-CodexDiagnostic -Path $DiagnosticsPath -Message 'Codex final response is missing or blank.'
    }

    $Failure = ''
    if (-not $EventValid) {
        $Failure = 'Codex JSON event validation failed.'
    }
    if (-not $FinalValid -and [string]::IsNullOrWhiteSpace($Failure)) {
        $Failure = 'Codex final response is missing or blank.'
    }

    $SafeDiagnosticsPath = Assert-CodexSafeRegularFile -Path $DiagnosticsPath -Label 'Diagnostics'
    $DiagnosticsLineCountBeforeRollout = @(
        Get-Content -Encoding UTF8 -LiteralPath $SafeDiagnosticsPath
    ).Count
    $Rollout = $null
    if (-not [string]::IsNullOrWhiteSpace($ThreadId)) {
        $Rollout = Get-CodexPersistedRollout `
            -Workspace $WorkspacePath `
            -SessionRoot $SessionRoot `
            -FilesBefore $FilesBefore `
            -ThreadId $ThreadId `
            -DiagnosticsPath $DiagnosticsPath
    }
    if (-not $Rollout) {
        $SafeDiagnosticsPath = Assert-CodexSafeRegularFile -Path $DiagnosticsPath -Label 'Diagnostics'
        $RolloutFailure = @(
            Get-Content -Encoding UTF8 -LiteralPath $SafeDiagnosticsPath |
                Select-Object -Skip $DiagnosticsLineCountBeforeRollout |
                Where-Object { -not [string]::IsNullOrWhiteSpace($_) } |
                Select-Object -First 1
        )
        if ($RolloutFailure.Count -gt 0 -and [string]::IsNullOrWhiteSpace($Failure)) {
            $Failure = [string]$RolloutFailure[0]
        }
        Add-CodexDiagnostic -Path $DiagnosticsPath -Message 'Persisted role rollout was not found.'
    }

    $ActualModel = if ($Rollout) { $Rollout.model } else { '' }
    $ActualEffort = if ($Rollout) { $Rollout.reasoning_effort } else { '' }
    $ActualSandbox = if ($Rollout) { $Rollout.sandbox } else { '' }
    $Completion = if ($Rollout) { $Rollout.completion } else { '' }
    $TupleValid = (
        $ActualModel -eq $Contract.model -and
        $ActualEffort -eq $Contract.reasoning_effort -and
        $ActualSandbox -eq $Contract.sandbox
    )
    if (-not $TupleValid) {
        Add-CodexDiagnostic -Path $DiagnosticsPath -Message 'Persisted role tuple does not match the role contract.'
        if ([string]::IsNullOrWhiteSpace($Failure)) {
            $Failure = 'Persisted role tuple does not match the role contract.'
        }
    }
    $RolloutValid = (
        $null -ne $Rollout -and
        $Rollout.json_valid -and
        -not $Rollout.is_ephemeral -and
        $Completion -eq 'task_complete' -and
        $TupleValid
    )
    if ($Rollout -and $Completion -ne 'task_complete') {
        Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Persisted role completion is '$Completion'."
        if ([string]::IsNullOrWhiteSpace($Failure)) {
            $Failure = "Persisted role completion is '$Completion'."
        }
    }
    if ($ExitCode -ne 0) {
        Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Codex exited with code $ExitCode."
        if ([string]::IsNullOrWhiteSpace($Failure)) {
            $Failure = "Codex exited with code $ExitCode."
        }
    }
    if ([string]::IsNullOrWhiteSpace($Failure) -and -not ($ExitCode -eq 0 -and $EventValid -and $FinalValid -and $RolloutValid)) {
        $Failure = 'Role session validation failed.'
    }

    return [pscustomobject]@{
        role = $Role
        thread_id = $ThreadId
        model = $ActualModel
        reasoning_effort = $ActualEffort
        sandbox = $ActualSandbox
        completion = $Completion
        exit_code = $ExitCode
        valid = [bool]($ExitCode -eq 0 -and $EventValid -and $FinalValid -and $RolloutValid)
        failure = $Failure
        events = $EventsPath
        diagnostics = $DiagnosticsPath
        final = $FinalPath
        source_rollout = if ($Rollout) { $Rollout.path } else { '' }
        started_at = if ($Rollout) { $Rollout.started_at } else { '' }
        completed_at = if ($Rollout) { $Rollout.completed_at } else { '' }
        output_schema = $SchemaPath
    }
}
