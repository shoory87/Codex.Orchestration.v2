function New-PilotRolloutState {
    return [pscustomobject]@{
        valid = $true
        error = ''
        total_bytes = [long]0
        record_count = 0
        previous_timestamp = [DateTimeOffset]::MinValue
        metadata_count = 0
        meta_id = ''
        meta_session_id = ''
        meta_ephemeral_valid = $false
        meta_timestamp = ''
        meta_payload_timestamp = ''
        context_count = 0
        contexts_valid = $true
        completion_count = 0
        completion_type = ''
        completion_timestamp = ''
        sha256 = ''
    }
}

function Add-PilotRolloutLine {
    param(
        [Parameter(Mandatory = $true)][byte[]]$Bytes,
        [Parameter(Mandatory = $true)][pscustomobject]$State,
        [Parameter(Mandatory = $true)][pscustomobject]$Dispatch
    )
    $Length = $Bytes.Length
    if ($Length -gt 0 -and $Bytes[$Length - 1] -eq 13) {
        $Length--
    }
    if ($Length -eq 0) {
        return
    }
    try {
        $Utf8 = New-Object System.Text.UTF8Encoding($false, $true)
        $Line = $Utf8.GetString($Bytes, 0, $Length)
    }
    catch {
        $State.valid = $false
        $State.error = 'rollout contains invalid UTF-8'
        return
    }
    if ($Line.Length -gt $script:PilotMaxLineChars) {
        $State.valid = $false
        $State.error = 'rollout line exceeds the character limit'
        return
    }
    $State.record_count++
    if ($State.record_count -gt $script:PilotMaxRecords) {
        $State.valid = $false
        $State.error = 'rollout exceeds the record limit'
        return
    }
    try {
        $Record = $Line | ConvertFrom-Json -ErrorAction Stop
    }
    catch {
        $State.valid = $false
        $State.error = 'rollout line is not JSON'
        return
    }
    $Timestamp = [DateTimeOffset]::MinValue
    if (
        $Record -isnot [pscustomobject] -or
        $Record.type -isnot [string] -or
        $Record.timestamp -isnot [string] -or
        -not [DateTimeOffset]::TryParse([string]$Record.timestamp, [ref]$Timestamp) -or
        $Timestamp -lt $State.previous_timestamp
    ) {
        $State.valid = $false
        $State.error = 'rollout record or timestamp is invalid'
        return
    }
    $State.previous_timestamp = $Timestamp
    switch ([string]$Record.type) {
        'session_meta' {
            $State.metadata_count++
            if ($Record.payload -isnot [pscustomobject]) {
                $State.valid = $false
                $State.error = 'rollout session metadata is invalid'
                return
            }
            $State.meta_id = [string]$Record.payload.id
            $State.meta_session_id = [string]$Record.payload.session_id
            $State.meta_timestamp = [string]$Record.timestamp
            $State.meta_payload_timestamp = [string]$Record.payload.timestamp
            $HasEphemeral = $Record.payload.PSObject.Properties.Name -ccontains 'is_ephemeral'
            $State.meta_ephemeral_valid = -not $HasEphemeral -or (
                $Record.payload.is_ephemeral -is [bool] -and
                -not [bool]$Record.payload.is_ephemeral
            )
        }
        'turn_context' {
            $State.context_count++
            $State.contexts_valid = $State.contexts_valid -and
                $Record.payload -is [pscustomobject] -and
                $Record.payload.model -ceq $Dispatch.model -and
                $Record.payload.effort -ceq $Dispatch.reasoning_effort -and
                $Record.payload.sandbox_policy -is [pscustomobject] -and
                $Record.payload.sandbox_policy.type -ceq $Dispatch.sandbox
        }
        'event_msg' {
            if ($Record.payload.type -cin @('task_complete', 'turn_aborted')) {
                $State.completion_count++
                $State.completion_type = [string]$Record.payload.type
                $State.completion_timestamp = [string]$Record.timestamp
            }
        }
    }
}

function Read-PilotRolloutStream {
    param(
        [Parameter(Mandatory = $true)][System.IO.FileStream]$Stream,
        [Parameter(Mandatory = $true)][pscustomobject]$Dispatch
    )
    $State = New-PilotRolloutState
    if ($Stream.Length -gt $script:PilotMaxRolloutBytes) {
        $State.valid = $false
        $State.error = 'rollout exceeds the total byte limit'
        return $State
    }
    $Buffer = New-Object byte[] 4096
    $Line = New-Object System.IO.MemoryStream
    try {
        while (($Read = $Stream.Read($Buffer, 0, $Buffer.Length)) -gt 0) {
            $State.total_bytes += $Read
            if ($State.total_bytes -gt $script:PilotMaxRolloutBytes) {
                $State.valid = $false
                $State.error = 'rollout exceeds the total byte limit'
                break
            }
            for ($Index = 0; $Index -lt $Read; $Index++) {
                if ($Buffer[$Index] -eq 10) {
                    Add-PilotRolloutLine -Bytes $Line.ToArray() -State $State -Dispatch $Dispatch
                    $Line.SetLength(0)
                    if (-not $State.valid) { break }
                    continue
                }
                if ($Line.Length -ge $script:PilotMaxLineBytes) {
                    $State.valid = $false
                    $State.error = 'rollout line exceeds the byte limit'
                    break
                }
                $Line.WriteByte($Buffer[$Index])
            }
            if (-not $State.valid) { break }
        }
        if ($State.valid -and $Line.Length -gt 0) {
            Add-PilotRolloutLine -Bytes $Line.ToArray() -State $State -Dispatch $Dispatch
        }
    }
    finally {
        $Line.Dispose()
    }
    if ($State.valid) {
        $Stream.Position = 0
        $Hash = [System.Security.Cryptography.SHA256]::Create()
        try {
            $State.sha256 = ConvertTo-PilotHex -Bytes $Hash.ComputeHash($Stream)
        }
        finally {
            $Hash.Dispose()
        }
    }
    return $State
}

function Read-PilotRolloutEvidence {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$SessionRoot,
        [Parameter(Mandatory = $true)][pscustomobject]$Dispatch
    )
    if ([System.IO.Path]::GetExtension($Path) -cne '.jsonl') {
        return [pscustomobject]@{ valid = $false; error = 'rollout extension is invalid' }
    }
    $Before = Get-PilotLockedFileHash `
        -Root $SessionRoot `
        -Path $Path `
        -MaxBytes $script:PilotMaxRolloutBytes
    if ($null -eq $Before) {
        return [pscustomobject]@{ valid = $false; error = 'rollout path or pre-open hash is unsafe' }
    }
    $Stream = $null
    try {
        $Stream = Open-PilotLockedFile -Path $Path
        if (-not (Test-PilotReparseSafePath -Root $SessionRoot -Path $Path)) {
            return [pscustomobject]@{ valid = $false; error = 'rollout path changed before open' }
        }
        $State = Read-PilotRolloutStream -Stream $Stream -Dispatch $Dispatch
        if (
            -not $State.valid -or
            -not (Test-PilotReparseSafePath -Root $SessionRoot -Path $Path) -or
            $State.total_bytes -ne $Before.size -or
            $State.sha256 -cne $Before.sha256
        ) {
            $ErrorMessage = if ($State.error) { $State.error } else { 'rollout changed during validation' }
            return [pscustomobject]@{ valid = $false; error = $ErrorMessage }
        }
    }
    catch {
        return [pscustomobject]@{ valid = $false; error = 'rollout could not be opened safely' }
    }
    finally {
        if ($Stream) { $Stream.Dispose() }
    }
    $DispatchStarted = [DateTimeOffset]::MinValue
    $DispatchCompleted = [DateTimeOffset]::MinValue
    $MetaStarted = [DateTimeOffset]::MinValue
    $MetaPayloadStarted = [DateTimeOffset]::MinValue
    $RolloutCompleted = [DateTimeOffset]::MinValue
    $TimesValid = [DateTimeOffset]::TryParse([string]$Dispatch.started_at, [ref]$DispatchStarted) -and
        [DateTimeOffset]::TryParse([string]$Dispatch.completed_at, [ref]$DispatchCompleted) -and
        [DateTimeOffset]::TryParse($State.meta_timestamp, [ref]$MetaStarted) -and
        [DateTimeOffset]::TryParse($State.meta_payload_timestamp, [ref]$MetaPayloadStarted) -and
        [DateTimeOffset]::TryParse($State.completion_timestamp, [ref]$RolloutCompleted)
    $Valid = $State.metadata_count -eq 1 -and
        $State.meta_id -ceq $Dispatch.thread_id -and
        $State.meta_session_id -ceq $Dispatch.thread_id -and
        $State.meta_ephemeral_valid -and
        $MetaPayloadStarted -le $MetaStarted -and
        $State.context_count -gt 0 -and $State.contexts_valid -and
        $State.completion_count -eq 1 -and $State.completion_type -ceq 'task_complete' -and
        $TimesValid -and $DispatchStarted -eq $MetaStarted -and $DispatchCompleted -eq $RolloutCompleted
    return [pscustomobject]@{
        valid = [bool]$Valid
        error = if ($Valid) { '' } else { 'rollout evidence does not match the dispatch' }
    }
}
