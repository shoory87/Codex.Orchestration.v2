$script:CodexRoleNames = @('deep-reasoner', 'worker', 'runner', 'reviewer')
$script:CodexValidBaseRoutes = @(
    'runner',
    'worker,reviewer',
    'deep-reasoner,worker,reviewer'
)
$script:CodexUpstreamContextLimit = 12000

function Get-CodexBaseRoute {
    param([Parameter(Mandatory = $true)][AllowEmptyString()][string]$Route)

    $Roles = @($Route -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne '' })
    $RouteKey = $Roles -join ','
    if ($script:CodexValidBaseRoutes -notcontains $RouteKey) {
        throw "Unsupported Codex orchestration route '$Route'."
    }
    return $Roles
}

function Get-CodexBoundedUpstreamContext {
    param(
        [Parameter(Mandatory = $true)]
        [AllowEmptyCollection()]
        [System.Collections.Generic.List[string]]$Entries
    )

    $Context = $Entries -join ([Environment]::NewLine + [Environment]::NewLine)
    if ($Context.Length -le $script:CodexUpstreamContextLimit) {
        return $Context
    }
    return $Context.Substring($Context.Length - $script:CodexUpstreamContextLimit)
}

function ConvertFrom-CodexReviewerOutput {
    param([Parameter(Mandatory = $true)][string]$Text)

    try {
        $Review = $Text | ConvertFrom-Json -ErrorAction Stop
    }
    catch {
        return $null
    }
    if ($Review -isnot [pscustomobject]) {
        return $null
    }
    $PropertyNames = @($Review.PSObject.Properties.Name)
    if ($PropertyNames.Count -ne 3) {
        return $null
    }
    foreach ($Name in @('verdict', 'summary', 'findings')) {
        if ($PropertyNames -notcontains $Name) {
            return $null
        }
    }
    if ($Review.verdict -notin @('approved', 'changes_required')) {
        return $null
    }
    if ($Review.summary -isnot [string] -or [string]::IsNullOrWhiteSpace($Review.summary)) {
        return $null
    }
    if ($null -eq $Review.findings -or $Review.findings -isnot [System.Array]) {
        return $null
    }
    foreach ($Finding in $Review.findings) {
        if ($Finding -isnot [string] -or [string]::IsNullOrWhiteSpace($Finding)) {
            return $null
        }
    }
    return $Review
}

function Test-CodexPathTraversal {
    param([Parameter(Mandatory = $true)][string]$Path)

    return @($Path -split '[\\/]' | Where-Object { $_ -eq '..' }).Count -gt 0
}

function Get-CodexContainedPath {
    param(
        [Parameter(Mandatory = $true)][string]$Root,
        [Parameter(Mandatory = $true)][string]$Child,
        [Parameter(Mandatory = $true)][string]$Label
    )

    $RootPath = [System.IO.Path]::GetFullPath($Root).TrimEnd(
        [System.IO.Path]::DirectorySeparatorChar,
        [System.IO.Path]::AltDirectorySeparatorChar
    )
    $ChildPath = [System.IO.Path]::GetFullPath($Child)
    $Prefix = $RootPath + [System.IO.Path]::DirectorySeparatorChar
    if (-not $ChildPath.StartsWith($Prefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "$Label path escapes its allowed root: $ChildPath"
    }
    return $ChildPath
}

function Get-CodexRoleContract {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$Workspace,
        [Parameter(Mandatory = $true)][string]$Role
    )

    if ($script:CodexRoleNames -notcontains $Role) {
        throw "Unknown Codex orchestration role '$Role'."
    }
    if (Test-CodexPathTraversal -Path $Workspace) {
        throw "Workspace path must not contain parent traversal: $Workspace"
    }
    if (-not (Test-Path -LiteralPath $Workspace -PathType Container)) {
        throw "Workspace directory is missing: $Workspace"
    }
    $WorkspacePath = (Resolve-Path -LiteralPath $Workspace).Path
    $ContractCandidate = Join-Path $WorkspacePath ".codex\agents\$Role.toml"
    $ContractPath = Get-CodexContainedPath -Root $WorkspacePath -Child $ContractCandidate -Label 'Role contract'
    if (-not (Test-Path -LiteralPath $ContractPath -PathType Leaf)) {
        throw "Role contract is missing: $ContractPath"
    }

    $Text = Get-Content -Raw -Encoding UTF8 -LiteralPath $ContractPath
    $Values = @{}
    foreach ($Line in ($Text -split "`r?`n")) {
        if ($Line -match '^\s*(model|model_reasoning_effort|sandbox_mode)\s*=\s*"([^"]*)"\s*$') {
            $Key = $Matches[1]
            if ($Values.ContainsKey($Key)) {
                throw "Role '$Role' contains duplicate $Key values."
            }
            $Values[$Key] = $Matches[2]
        }
    }
    foreach ($Key in @('model', 'model_reasoning_effort', 'sandbox_mode')) {
        if (-not $Values.ContainsKey($Key) -or [string]::IsNullOrWhiteSpace([string]$Values[$Key])) {
            throw "Role '$Role' is missing required $Key."
        }
    }

    $InstructionMatches = [regex]::Matches(
        $Text,
        '(?ms)^\s*developer_instructions\s*=\s*"""(.*?)"""\s*$'
    )
    if ($InstructionMatches.Count -ne 1) {
        throw "Role '$Role' must define developer_instructions exactly once as a triple-quoted string."
    }
    $DeveloperInstructions = $InstructionMatches[0].Groups[1].Value.Trim()
    if ([string]::IsNullOrWhiteSpace($DeveloperInstructions)) {
        throw "Role '$Role' developer_instructions must not be empty."
    }

    return [pscustomobject]@{
        role = $Role
        model = [string]$Values.model
        reasoning_effort = [string]$Values.model_reasoning_effort
        sandbox = [string]$Values.sandbox_mode
        developer_instructions = $DeveloperInstructions
    }
}

function Get-CodexSessionFiles {
    param([Parameter(Mandatory = $true)][string]$SessionRoot)

    if (-not (Test-Path -LiteralPath $SessionRoot -PathType Container)) {
        return @()
    }
    return @(
        Get-ChildItem -LiteralPath $SessionRoot -Filter '*.jsonl' -File -Recurse |
            ForEach-Object FullName
    )
}

function Add-CodexDiagnostic {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$Message
    )

    Add-Content -Encoding UTF8 -LiteralPath $Path -Value $Message
}

function Get-CodexPersistedRollout {
    param(
        [Parameter(Mandatory = $true)][string]$SessionRoot,
        [Parameter(Mandatory = $true)][hashtable]$FilesBefore,
        [Parameter(Mandatory = $true)][string]$ThreadId,
        [Parameter(Mandatory = $true)][string]$DiagnosticsPath
    )

    foreach ($Path in Get-CodexSessionFiles -SessionRoot $SessionRoot) {
        if ($FilesBefore.ContainsKey($Path)) {
            continue
        }
        $Records = [System.Collections.Generic.List[object]]::new()
        $RolloutJsonValid = $true
        $LineNumber = 0
        foreach ($Line in Get-Content -Encoding UTF8 -LiteralPath $Path) {
            $LineNumber++
            if ([string]::IsNullOrWhiteSpace($Line)) {
                continue
            }
            try {
                $Record = $Line | ConvertFrom-Json -ErrorAction Stop
                $Records.Add($Record)
            }
            catch {
                $RolloutJsonValid = $false
                Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Invalid rollout JSON in $Path at line $LineNumber."
            }
        }
        $Meta = $Records | Where-Object {
            $_.type -eq 'session_meta' -and [string]$_.payload.id -eq $ThreadId
        } | Select-Object -First 1
        if (-not $Meta) {
            continue
        }
        $Context = $Records | Where-Object type -eq 'turn_context' | Select-Object -First 1
        $Completion = $Records | Where-Object {
            $_.type -eq 'event_msg' -and $_.payload.type -in @('task_complete', 'turn_aborted')
        } | Select-Object -Last 1
        $IsEphemeral = $false
        if ($null -ne $Meta.payload.PSObject.Properties['is_ephemeral']) {
            $IsEphemeral = [bool]$Meta.payload.is_ephemeral
        }
        return [pscustomobject]@{
            path = $Path
            json_valid = $RolloutJsonValid
            is_ephemeral = $IsEphemeral
            model = if ($Context) { [string]$Context.payload.model } else { '' }
            reasoning_effort = if ($Context) { [string]$Context.payload.effort } else { '' }
            sandbox = if ($Context) { [string]$Context.payload.sandbox_policy.type } else { '' }
            started_at = [string]$Meta.timestamp
            completed_at = if ($Completion) { [string]$Completion.timestamp } else { '' }
            completion = if ($Completion) { [string]$Completion.payload.type } else { '' }
        }
    }
    return $null
}
