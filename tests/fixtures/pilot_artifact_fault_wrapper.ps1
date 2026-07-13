[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Workspace,
    [Parameter(Mandatory = $true)][string]$Route,
    [Parameter(Mandatory = $true)][string]$TaskPrompt,
    [AllowNull()][object]$ResolvedPilotRoleProfile = $null,
    [Parameter(Mandatory = $true)][string]$OutputDirectory
)
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'Invoke-CodexOrchestration.Real.ps1') @PSBoundParameters | Out-Null
$Fault = [Environment]::GetEnvironmentVariable('PILOT_STUB_ARTIFACT_FAULT', 'Process')
if ([string]::IsNullOrWhiteSpace($Fault)) { return }
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$SummaryPath = Join-Path $OutputDirectory 'route-summary.json'
$DispatchPath = Join-Path $OutputDirectory 'dispatches.jsonl'
$Summary = Get-Content -Raw -Encoding UTF8 -LiteralPath $SummaryPath | ConvertFrom-Json
$Dispatches = @(Get-Content -Encoding UTF8 -LiteralPath $DispatchPath | ForEach-Object { $_ | ConvertFrom-Json })
$RolloutFaults = @(
    'dispatch-malformed-rollout', 'dispatch-thread-mismatch', 'dispatch-session-id-mismatch',
    'dispatch-rollout-model', 'dispatch-rollout-effort', 'dispatch-rollout-sandbox',
    'dispatch-rollout-completion', 'dispatch-rollout-started', 'dispatch-rollout-completed',
    'dispatch-ephemeral', 'dispatch-payload-after-outer',
    'dispatch-oversized-line', 'dispatch-excessive-records'
)
switch ($Fault) {
    'summary-missing-field' { $Summary.PSObject.Properties.Remove('base_route') }
    'summary-wrong-type' { $Summary.success = 'true' }
    'summary-wrong-base-route' { $Summary.base_route = @('runner') }
    'summary-wrong-actual-route' { $Summary.actual_route = @('worker') }
    'summary-recovery-mismatch' { $Summary.recovery_count = 1 }
    'summary-wrong-artifact' { $Summary.final = Join-Path $OutputDirectory 'other-final.txt' }
    'dispatch-missing-field' { $Dispatches[0].PSObject.Properties.Remove('model') }
    'dispatch-wrong-type' { $Dispatches[0].exit_code = '0' }
    'dispatch-wrong-role' { $Dispatches[0].requested_role = 'runner' }
    'dispatch-wrong-order' { [array]::Reverse($Dispatches) }
    'dispatch-wrong-count' { $Dispatches = @($Dispatches | Select-Object -First ($Dispatches.Count - 1)) }
    'dispatch-wrong-tuple' { $Dispatches[0].model = 'wrong-model' }
    'dispatch-duplicate-thread' { $Dispatches[1].thread_id = $Dispatches[0].thread_id }
    'dispatch-invalid-timestamp' { $Dispatches[0].started_at = 'not-a-timestamp' }
    'dispatch-overlap' {
        $Dispatches[1].started_at = '2000-01-01T00:00:00Z'
        $Dispatches[1].completed_at = '2000-01-01T00:00:01Z'
    }
    'dispatch-wrong-completion' { $Dispatches[0].completion = 'turn_aborted' }
    'dispatch-wrong-exit' { $Dispatches[0].exit_code = 7 }
    'dispatch-blank-rollout' { $Dispatches[0].source_rollout = '' }
    'dispatch-missing-rollout' { $Dispatches[0].source_rollout = Join-Path $OutputDirectory 'missing.jsonl' }
    'dispatch-outside-rollout' {
        $OutsidePath = Join-Path $OutputDirectory 'outside-rollout.jsonl'
        Copy-Item -LiteralPath $Dispatches[0].source_rollout -Destination $OutsidePath
        $Dispatches[0].source_rollout = $OutsidePath
    }
    'dispatch-wrong-existing-rollout' { $Dispatches[0].source_rollout = $Dispatches[1].source_rollout }
    'dispatch-reparse-rollout' {
        $Outside = Join-Path $OutputDirectory 'reparse-target'
        New-Item -ItemType Directory -Path $Outside | Out-Null
        $Name = Split-Path -Leaf ([string]$Dispatches[0].source_rollout)
        Copy-Item -LiteralPath $Dispatches[0].source_rollout -Destination (Join-Path $Outside $Name)
        $Link = Join-Path (Split-Path -Parent ([string]$Dispatches[0].source_rollout)) 'reparse-link'
        try {
            New-Item -ItemType Junction -Path $Link -Target $Outside -ErrorAction Stop | Out-Null
            $Dispatches[0].source_rollout = Join-Path $Link $Name
        }
        catch {
            New-Item -ItemType File -Path (Join-Path $OutputDirectory 'reparse-unsupported.txt') | Out-Null
        }
    }
    default {
        if ($RolloutFaults -cnotcontains $Fault) { throw "Unsupported artifact fault: $Fault" }
        $RolloutPath = [string]$Dispatches[0].source_rollout
        if ($Fault -ceq 'dispatch-malformed-rollout') {
            [System.IO.File]::WriteAllText($RolloutPath, "{`n", $Utf8NoBom)
            break
        }
        if ($Fault -ceq 'dispatch-oversized-line') {
            $Huge = '{"timestamp":"' + [string]$Dispatches[0].completed_at +
                '","type":"event_msg","payload":{"type":"note","text":"' +
                ''.PadRight(1048577, 'X') + '"}}'
            [System.IO.File]::AppendAllText($RolloutPath, $Huge + [Environment]::NewLine, $Utf8NoBom)
            break
        }
        if ($Fault -ceq 'dispatch-excessive-records') {
            $Rows = [System.Collections.Generic.List[string]]::new()
            for ($Index = 0; $Index -lt 4097; $Index++) {
                $Rows.Add('{"timestamp":"' + [string]$Dispatches[0].completed_at +
                    '","type":"event_msg","payload":{"type":"note"}}')
            }
            [System.IO.File]::AppendAllLines($RolloutPath, $Rows, $Utf8NoBom)
            break
        }
        $Records = @(Get-Content -Encoding UTF8 -LiteralPath $RolloutPath | ForEach-Object { $_ | ConvertFrom-Json })
        $Meta = $Records | Where-Object type -ceq 'session_meta' | Select-Object -First 1
        $Context = $Records | Where-Object type -ceq 'turn_context' | Select-Object -First 1
        $Completion = $Records | Where-Object { $_.type -ceq 'event_msg' -and $_.payload.type -ceq 'task_complete' } | Select-Object -Last 1
        switch ($Fault) {
            'dispatch-thread-mismatch' { $Meta.payload.id = 'wrong-thread'; $Meta.payload.session_id = 'wrong-thread' }
            'dispatch-session-id-mismatch' { $Meta.payload.session_id = 'wrong-session' }
            'dispatch-rollout-model' { $Context.payload.model = 'wrong-model' }
            'dispatch-rollout-effort' { $Context.payload.effort = 'wrong-effort' }
            'dispatch-rollout-sandbox' { $Context.payload.sandbox_policy.type = 'danger-full-access' }
            'dispatch-rollout-completion' { $Completion.payload.type = 'turn_aborted' }
            'dispatch-rollout-started' { $Meta.timestamp = '2000-01-01T00:00:00Z' }
            'dispatch-rollout-completed' { $Completion.timestamp = '2099-01-01T00:00:00Z' }
            'dispatch-ephemeral' { $Meta.payload.is_ephemeral = $true }
            'dispatch-payload-after-outer' { $Meta.payload.timestamp = '2099-01-01T00:00:00Z' }
        }
        $RolloutJson = @($Records | ForEach-Object { $_ | ConvertTo-Json -Depth 12 -Compress }) -join [Environment]::NewLine
        [System.IO.File]::WriteAllText($RolloutPath, $RolloutJson + [Environment]::NewLine, $Utf8NoBom)
    }
}
$SummaryJson = $Summary | ConvertTo-Json -Depth 8
[System.IO.File]::WriteAllText($SummaryPath, $SummaryJson + [Environment]::NewLine, $Utf8NoBom)
$DispatchJson = @($Dispatches | ForEach-Object { $_ | ConvertTo-Json -Depth 4 -Compress }) -join [Environment]::NewLine
[System.IO.File]::WriteAllText($DispatchPath, $DispatchJson + [Environment]::NewLine, $Utf8NoBom)
