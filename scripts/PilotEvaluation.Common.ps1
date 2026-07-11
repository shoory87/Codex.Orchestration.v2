function Get-CaseNumbers {
    param([object]$Values)
    $Numbers = @(
        foreach ($Value in @($Values)) {
            foreach ($Part in ([string]$Value -split ',')) {
                [int]$Number = 0
                if (-not [int]::TryParse($Part, [ref]$Number) -or $Number -lt 1 -or $Number -gt 8) {
                    throw "Cases must contain only integers from 1 through 8; received '$Part'."
                }
                $Number
            }
        }
    )
    return $Numbers
}

function Assert-CaseOneBoundaries {
    $BoundaryPath = Join-Path $FixtureDir '01-boundaries.json'
    $Expected = Get-Content -Raw -Encoding UTF8 -LiteralPath $BoundaryPath | ConvertFrom-Json
    if ($Expected.Count -ne 5) {
        throw "Case 01 boundary fixture must contain exactly five entries."
    }
    $Readme = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $Root 'README.md')
    foreach ($Boundary in $Expected) {
        if (-not $Readme.Contains([string]$Boundary)) {
            throw "Case 01 UTF-8 boundary preflight failed: '$Boundary' was not found exactly in README.md."
        }
    }
}

function Initialize-RunDirectory {
    param([string]$Identifier)
    New-Item -ItemType Directory -Force -Path $ResultRoot | Out-Null
    $ResultRootPath = (Resolve-Path -LiteralPath $ResultRoot).Path
    $Candidate = [System.IO.Path]::GetFullPath((Join-Path $ResultRootPath $Identifier))
    $RequiredPrefix = $ResultRootPath + [System.IO.Path]::DirectorySeparatorChar
    if (-not $Candidate.StartsWith($RequiredPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Unsafe pilot result path: $Candidate"
    }
    if (Test-Path -LiteralPath $Candidate) {
        Remove-Item -LiteralPath $Candidate -Recurse -Force
    }
    New-Item -ItemType Directory -Path $Candidate | Out-Null
    return $Candidate
}

function New-IsolatedWorkspace {
    param([string]$Destination)
    New-Item -ItemType Directory -Path $Destination | Out-Null
    $Excluded = @('.git', '.worktrees', '.superpowers', 'work')
    foreach ($Item in Get-ChildItem -Force -LiteralPath $Root) {
        if ($Excluded -contains $Item.Name) {
            continue
        }
        Copy-Item -LiteralPath $Item.FullName -Destination $Destination -Recurse -Force
    }
}

function Get-SessionFiles {
    param([string]$SessionRoot)
    if (-not (Test-Path -LiteralPath $SessionRoot)) {
        return @()
    }
    return @(Get-ChildItem -LiteralPath $SessionRoot -Filter '*.jsonl' -File -Recurse | ForEach-Object FullName)
}

function Test-EventStream {
    param(
        [string]$EventsPath,
        [string]$DiagnosticsPath
    )
    $Valid = $true
    $ParentThreadId = ''
    $EventCount = 0
    $LineNumber = 0
    foreach ($Line in Get-Content -LiteralPath $EventsPath) {
        $LineNumber++
        if ([string]::IsNullOrWhiteSpace($Line)) {
            continue
        }
        $EventCount++
        try {
            $Event = $Line | ConvertFrom-Json -ErrorAction Stop
            if ($Event.type -eq 'thread.started' -and $Event.thread_id) {
                $ParentThreadId = [string]$Event.thread_id
            }
        }
        catch {
            $Valid = $false
            Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value "Invalid JSON stdout line $LineNumber."
        }
    }
    if ($EventCount -eq 0) {
        $Valid = $false
        Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value 'Codex emitted no JSON events.'
    }
    return [pscustomobject]@{
        valid = $Valid
        parent_thread_id = $ParentThreadId
    }
}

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
            $RequestedRole = $AgentId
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
    if ($Dispatches.Count -eq 0) {
        New-Item -ItemType File -Force -Path $TelemetryPath | Out-Null
    }
    else {
        $Dispatches | ForEach-Object { $_ | ConvertTo-Json -Compress } |
            Set-Content -Encoding UTF8 -LiteralPath $TelemetryPath
    }
    $RequiredFieldsValid = @(
        $Dispatches | Where-Object {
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
    $ActualRoles = @($Dispatches | ForEach-Object requested_role)
    $RequiredRolesPresent = @(
        Get-ExpectedRoles -Case $Case | Where-Object { $ActualRoles -notcontains $_ }
    ).Count -eq 0
    return $Dispatches.Count -gt 0 -and $RequiredFieldsValid -and $RequiredRolesPresent
}
