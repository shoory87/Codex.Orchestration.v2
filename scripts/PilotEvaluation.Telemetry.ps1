function Get-ExpectedRoles {
    param([int]$Case)
    if ($Case -in @(1, 2)) {
        return @('runner')
    }
    if ($Case -in @(3, 4, 5, 6)) {
        return @('worker', 'reviewer')
    }
    return @('deep-reasoner', 'worker', 'reviewer')
}

function Get-ConfiguredAgentContract {
    param([string]$Role)

    $Path = Join-Path $Root ".codex\agents\$Role.toml"
    $Values = @{}
    foreach ($Line in Get-Content -Encoding UTF8 -LiteralPath $Path) {
        if ($Line -match '^\s*(model|model_reasoning_effort|sandbox_mode)\s*=\s*"([^"]+)"\s*$') {
            $Values[$Matches[1]] = $Matches[2]
        }
    }
    foreach ($Key in @('model', 'model_reasoning_effort', 'sandbox_mode')) {
        if (-not $Values.ContainsKey($Key)) {
            throw "Agent '$Role' is missing configured $Key."
        }
    }
    return [pscustomobject]@{
        model = $Values.model
        reasoning_effort = $Values.model_reasoning_effort
        sandbox = $Values.sandbox_mode
    }
}

function Export-ChildTelemetry {
    param(
        [string]$SessionRoot,
        [string[]]$FilesBefore,
        [string]$ParentThreadId,
        [string]$TelemetryPath,
        [int]$Case
    )
    $Before = @{}
    foreach ($Path in $FilesBefore) {
        $Before[$Path] = $true
    }
    $Dispatches = [System.Collections.Generic.List[object]]::new()
    foreach ($Path in Get-SessionFiles -SessionRoot $SessionRoot) {
        if ($Before.ContainsKey($Path)) {
            continue
        }
        $Records = @(
            foreach ($Line in Get-Content -LiteralPath $Path) {
                if ([string]::IsNullOrWhiteSpace($Line)) {
                    continue
                }
                try {
                    $Line | ConvertFrom-Json -ErrorAction Stop
                }
                catch {
                    continue
                }
            }
        )
        $Meta = $Records | Where-Object type -eq 'session_meta' | Select-Object -First 1
        if (-not $Meta) {
            continue
        }
        $Spawn = $Meta.payload.source.subagent.thread_spawn
        if (-not $Spawn -or [string]$Spawn.parent_thread_id -ne $ParentThreadId) {
            continue
        }
        $Context = $Records | Where-Object type -eq 'turn_context' | Select-Object -First 1
        $CompletionRecord = $Records |
            Where-Object { $_.type -eq 'event_msg' -and $_.payload.type -in @('task_complete', 'turn_aborted') } |
            Select-Object -Last 1
        $RequestedRole = [string]$Spawn.agent_role
        $AgentId = [string]$Spawn.agent_path
        if ([string]::IsNullOrWhiteSpace($RequestedRole)) {
            $RequestedRole = ($AgentId -replace '\\', '/').Split('/')[-1]
        }
        if ([string]::IsNullOrWhiteSpace($AgentId)) {
            $AgentId = [string]$Meta.payload.agent_nickname
        }
        $Dispatches.Add([pscustomobject]@{
            requested_role = $RequestedRole
            agent_id = $AgentId
            thread_id = [string]$Meta.payload.id
            model = [string]$Context.payload.model
            reasoning_effort = [string]$Context.payload.effort
            sandbox = [string]$Context.payload.sandbox_policy.type
            started_at = [string]$Meta.timestamp
            completed_at = [string]$CompletionRecord.timestamp
            completion = [string]$CompletionRecord.payload.type
            source_rollout = $Path
        })
    }
    $OrderedDispatches = @($Dispatches | Sort-Object started_at)
    if ($OrderedDispatches.Count -eq 0) {
        New-Item -ItemType File -Force -Path $TelemetryPath | Out-Null
    }
    else {
        $OrderedDispatches | ForEach-Object { $_ | ConvertTo-Json -Compress } |
            Set-Content -Encoding UTF8 -LiteralPath $TelemetryPath
    }
    $RequiredFieldsValid = @(
        $OrderedDispatches | Where-Object {
            [string]::IsNullOrWhiteSpace($_.requested_role) -or
            [string]::IsNullOrWhiteSpace($_.agent_id) -or
            [string]::IsNullOrWhiteSpace($_.thread_id) -or
            [string]::IsNullOrWhiteSpace($_.model) -or
            [string]::IsNullOrWhiteSpace($_.reasoning_effort) -or
            [string]::IsNullOrWhiteSpace($_.sandbox) -or
            [string]::IsNullOrWhiteSpace($_.started_at) -or
            [string]::IsNullOrWhiteSpace($_.completed_at) -or
            $_.completion -ne 'task_complete'
        }
    ).Count -eq 0
    $ExpectedRoles = @(Get-ExpectedRoles -Case $Case)
    $RouteValid = $OrderedDispatches.Count -eq $ExpectedRoles.Count
    if ($RouteValid) {
        for ($Index = 0; $Index -lt $ExpectedRoles.Count; $Index++) {
            if ($OrderedDispatches[$Index].requested_role -ne $ExpectedRoles[$Index]) {
                $RouteValid = $false
                break
            }
        }
    }
    $ContractsValid = $true
    foreach ($Dispatch in $OrderedDispatches) {
        $Contract = Get-ConfiguredAgentContract -Role $Dispatch.requested_role
        if (
            $Dispatch.model -ne $Contract.model -or
            $Dispatch.reasoning_effort -ne $Contract.reasoning_effort -or
            $Dispatch.sandbox -ne $Contract.sandbox
        ) {
            $ContractsValid = $false
        }
    }
    return $OrderedDispatches.Count -gt 0 -and $RequiredFieldsValid -and $RouteValid -and $ContractsValid
}
