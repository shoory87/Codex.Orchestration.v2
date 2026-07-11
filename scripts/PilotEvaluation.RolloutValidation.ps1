function Test-PilotRolloutEvidence {
    param(
        [Parameter(Mandatory = $true)][pscustomobject]$Dispatch,
        [Parameter(Mandatory = $true)][int]$Index,
        [Parameter(Mandatory = $true)][string]$SessionRoot,
        [Parameter(Mandatory = $true)]
        [AllowEmptyCollection()]
        [System.Collections.Generic.List[string]]$Errors
    )
    if (-not (Test-Path -LiteralPath $SessionRoot -PathType Container)) {
        $Errors.Add("dispatch $Index session root is missing")
        return
    }
    $Source = [string]$Dispatch.source_rollout
    if ([string]::IsNullOrWhiteSpace($Source) -or -not (Test-Path -LiteralPath $Source -PathType Leaf)) {
        $Errors.Add("dispatch $Index source rollout is not persisted")
        return
    }
    $RootPath = (Resolve-Path -LiteralPath $SessionRoot).Path.TrimEnd(
        [System.IO.Path]::DirectorySeparatorChar,
        [System.IO.Path]::AltDirectorySeparatorChar
    )
    $RolloutPath = (Resolve-Path -LiteralPath $Source).Path
    $RequiredPrefix = $RootPath + [System.IO.Path]::DirectorySeparatorChar
    if (
        -not $RolloutPath.StartsWith($RequiredPrefix, [System.StringComparison]::OrdinalIgnoreCase) -or
        [System.IO.Path]::GetExtension($RolloutPath) -cne '.jsonl'
    ) {
        $Errors.Add("dispatch $Index source rollout is outside the sessions root")
        return
    }

    $Records = [System.Collections.Generic.List[object]]::new()
    $LineNumber = 0
    foreach ($Line in Get-Content -Encoding UTF8 -LiteralPath $RolloutPath) {
        $LineNumber++
        if ([string]::IsNullOrWhiteSpace($Line)) {
            continue
        }
        try {
            $Record = $Line | ConvertFrom-Json -ErrorAction Stop
        }
        catch {
            $Errors.Add("dispatch $Index rollout line $LineNumber is not JSON")
            return
        }
        if ($Record -isnot [pscustomobject] -or $Record.type -isnot [string]) {
            $Errors.Add("dispatch $Index rollout line $LineNumber is not a typed record")
            return
        }
        $Records.Add($Record)
    }
    if ($Records.Count -eq 0) {
        $Errors.Add("dispatch $Index rollout contains no records")
        return
    }

    $PreviousTimestamp = [DateTimeOffset]::MinValue
    foreach ($Record in $Records) {
        $Timestamp = [DateTimeOffset]::MinValue
        if (
            $Record.timestamp -isnot [string] -or
            -not [DateTimeOffset]::TryParse([string]$Record.timestamp, [ref]$Timestamp) -or
            $Timestamp -lt $PreviousTimestamp
        ) {
            $Errors.Add("dispatch $Index rollout timestamps are invalid")
            return
        }
        $PreviousTimestamp = $Timestamp
    }

    $Metadata = @($Records | Where-Object type -ceq 'session_meta')
    $Contexts = @($Records | Where-Object type -ceq 'turn_context')
    $Completions = @($Records | Where-Object {
        $_.type -ceq 'event_msg' -and $_.payload.type -cin @('task_complete', 'turn_aborted')
    })
    if ($Metadata.Count -ne 1 -or $Metadata[0].payload -isnot [pscustomobject]) {
        $Errors.Add("dispatch $Index rollout session metadata is invalid")
        return
    }
    $Meta = $Metadata[0]
    if (
        $Meta.payload.id -isnot [string] -or
        $Meta.payload.session_id -isnot [string] -or
        [string]$Meta.payload.id -cne [string]$Dispatch.thread_id -or
        [string]$Meta.payload.session_id -cne [string]$Dispatch.thread_id
    ) {
        $Errors.Add("dispatch $Index rollout thread identifiers do not match")
    }
    if (
        $Meta.payload.PSObject.Properties.Name -cnotcontains 'is_ephemeral' -or
        $Meta.payload.is_ephemeral -isnot [bool] -or
        [bool]$Meta.payload.is_ephemeral
    ) {
        $Errors.Add("dispatch $Index rollout is not a non-ephemeral session")
    }
    if (
        $Meta.payload.timestamp -isnot [string] -or
        [string]$Meta.payload.timestamp -cne [string]$Meta.timestamp
    ) {
        $Errors.Add("dispatch $Index rollout metadata timestamp is invalid")
    }

    if ($Contexts.Count -eq 0) {
        $Errors.Add("dispatch $Index rollout turn context is missing")
    }
    foreach ($Context in $Contexts) {
        if (
            $Context.payload -isnot [pscustomobject] -or
            $Context.payload.model -cne $Dispatch.model -or
            $Context.payload.effort -cne $Dispatch.reasoning_effort -or
            $Context.payload.sandbox_policy -isnot [pscustomobject] -or
            $Context.payload.sandbox_policy.type -cne $Dispatch.sandbox
        ) {
            $Errors.Add("dispatch $Index rollout role tuple does not match")
            break
        }
    }
    if ($Completions.Count -ne 1 -or $Completions[0].payload.type -cne 'task_complete') {
        $Errors.Add("dispatch $Index rollout completion is invalid")
        return
    }

    $DispatchStarted = [DateTimeOffset]::MinValue
    $DispatchCompleted = [DateTimeOffset]::MinValue
    $MetaStarted = [DateTimeOffset]::MinValue
    $RolloutCompleted = [DateTimeOffset]::MinValue
    $TimesValid = [DateTimeOffset]::TryParse([string]$Dispatch.started_at, [ref]$DispatchStarted) -and
        [DateTimeOffset]::TryParse([string]$Dispatch.completed_at, [ref]$DispatchCompleted) -and
        [DateTimeOffset]::TryParse([string]$Meta.timestamp, [ref]$MetaStarted) -and
        [DateTimeOffset]::TryParse([string]$Completions[0].timestamp, [ref]$RolloutCompleted)
    if (
        -not $TimesValid -or
        $DispatchStarted -ne $MetaStarted -or
        $DispatchCompleted -ne $RolloutCompleted
    ) {
        $Errors.Add("dispatch $Index timestamps do not match the rollout")
    }
}
