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

    if (Test-CodexPathTraversal -Path $OutputDirectory) {
        throw "Output directory path must not contain parent traversal: $OutputDirectory"
    }
    $Contract = Resolve-CodexRoleContract -Workspace $Workspace -Role $Role -Snapshot $RoleContract
    $WorkspacePath = (Resolve-Path -LiteralPath $Workspace).Path
    $OutputPath = [System.IO.Path]::GetFullPath($OutputDirectory)
    New-Item -ItemType Directory -Force -Path $OutputPath | Out-Null

    $EventsPath = Get-CodexContainedPath -Root $OutputPath -Child (Join-Path $OutputPath 'events.jsonl') -Label 'Events'
    $DiagnosticsPath = Get-CodexContainedPath -Root $OutputPath -Child (Join-Path $OutputPath 'diagnostics.log') -Label 'Diagnostics'
    $RawDiagnosticsPath = Get-CodexContainedPath -Root $OutputPath -Child (Join-Path $OutputPath 'diagnostics.raw') -Label 'Raw diagnostics'
    $FinalPath = Get-CodexContainedPath -Root $OutputPath -Child (Join-Path $OutputPath 'final.txt') -Label 'Final response'
    foreach ($Path in @($EventsPath, $DiagnosticsPath, $RawDiagnosticsPath, $FinalPath)) {
        if (Test-Path -LiteralPath $Path) {
            Remove-Item -Force -LiteralPath $Path
        }
    }
    New-Item -ItemType File -Path $DiagnosticsPath | Out-Null

    $SchemaPath = ''
    if (-not [string]::IsNullOrWhiteSpace($OutputSchema)) {
        if (Test-CodexPathTraversal -Path $OutputSchema) {
            throw "Output schema path must not contain parent traversal: $OutputSchema"
        }
        $SchemaPath = Get-CodexContainedPath -Root $WorkspacePath -Child $OutputSchema -Label 'Output schema'
        if (-not (Test-Path -LiteralPath $SchemaPath -PathType Leaf)) {
            throw "Output schema is missing: $SchemaPath"
        }
    }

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
    $FilesBefore = @{}
    foreach ($Path in Get-CodexSessionFiles -SessionRoot $SessionRoot) {
        $FilesBefore[$Path] = $true
    }

    $CodexArguments = @(
        'exec',
        '--cd', $WorkspacePath,
        '--skip-git-repo-check',
        '--json',
        '--ignore-user-config',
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
            $EventWriter = New-Object System.IO.StreamWriter($EventsPath, $false, $Utf8NoBom)
            try {
                $Prompt |
                    & codex @CodexArguments 2> $RawDiagnosticsPath |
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

    if (Test-Path -LiteralPath $RawDiagnosticsPath -PathType Leaf) {
        Get-Content -LiteralPath $RawDiagnosticsPath |
            Set-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath
        Remove-Item -Force -LiteralPath $RawDiagnosticsPath
    }

    $EventValid = $true
    $EventCount = 0
    $ThreadId = ''
    $LineNumber = 0
    if (-not (Test-Path -LiteralPath $EventsPath -PathType Leaf)) {
        $EventValid = $false
        Add-CodexDiagnostic -Path $DiagnosticsPath -Message 'Codex emitted no JSON event artifact.'
    }
    else {
        foreach ($Line in Get-Content -Encoding UTF8 -LiteralPath $EventsPath) {
            $LineNumber++
            if ([string]::IsNullOrWhiteSpace($Line)) {
                continue
            }
            $EventCount++
            try {
                $Event = $Line | ConvertFrom-Json -ErrorAction Stop
                if ($Event.type -eq 'thread.started' -and -not [string]::IsNullOrWhiteSpace([string]$Event.thread_id)) {
                    $ThreadId = [string]$Event.thread_id
                }
            }
            catch {
                $EventValid = $false
                Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Invalid JSON stdout line $LineNumber."
            }
        }
    }
    if ($EventCount -eq 0) {
        $EventValid = $false
        Add-CodexDiagnostic -Path $DiagnosticsPath -Message 'Codex emitted no nonblank JSON events.'
    }
    if ([string]::IsNullOrWhiteSpace($ThreadId)) {
        $EventValid = $false
        Add-CodexDiagnostic -Path $DiagnosticsPath -Message 'Codex did not emit a thread.started ID.'
    }

    $FinalValid = $false
    if (Test-Path -LiteralPath $FinalPath -PathType Leaf) {
        $FinalContent = Get-Content -Raw -Encoding UTF8 -LiteralPath $FinalPath
        $FinalValid = -not [string]::IsNullOrWhiteSpace($FinalContent)
    }
    if (-not $FinalValid) {
        Add-CodexDiagnostic -Path $DiagnosticsPath -Message 'Codex final response is missing or blank.'
    }

    $Rollout = $null
    if (-not [string]::IsNullOrWhiteSpace($ThreadId)) {
        $Rollout = Get-CodexPersistedRollout `
            -SessionRoot $SessionRoot `
            -FilesBefore $FilesBefore `
            -ThreadId $ThreadId `
            -DiagnosticsPath $DiagnosticsPath
    }
    if (-not $Rollout) {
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
    }
    if ($ExitCode -ne 0) {
        Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Codex exited with code $ExitCode."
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
        events = $EventsPath
        diagnostics = $DiagnosticsPath
        final = $FinalPath
        source_rollout = if ($Rollout) { $Rollout.path } else { '' }
        started_at = if ($Rollout) { $Rollout.started_at } else { '' }
        completed_at = if ($Rollout) { $Rollout.completed_at } else { '' }
        output_schema = $SchemaPath
    }
}
