$script:CodexValidBaseRoutes = @(
    'runner',
    'worker,reviewer',
    'deep-reasoner,worker,reviewer'
)
$script:CodexUpstreamContextLimit = 12000

function Get-CodexBaseRoute {
    param([Parameter(Mandatory = $true)][AllowEmptyString()][string]$Route)

    $Roles = @($Route -split ',' | ForEach-Object { $_.Trim() })
    if (@($Roles | Where-Object { [string]::IsNullOrWhiteSpace($_) }).Count -gt 0) {
        throw "Codex orchestration route components must not be empty: '$Route'."
    }
    $RouteKey = $Roles -join ','
    if ($script:CodexValidBaseRoutes -cnotcontains $RouteKey) {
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

    $Separator = [Environment]::NewLine + [Environment]::NewLine
    $Context = $Entries -join $Separator
    if ($Context.Length -le $script:CodexUpstreamContextLimit) {
        return $Context
    }

    $Headers = [System.Collections.Generic.List[string]]::new()
    $Bodies = [System.Collections.Generic.List[string]]::new()
    foreach ($Entry in $Entries) {
        $Parts = @($Entry -split "`n", 2)
        $Headers.Add($Parts[0].TrimEnd("`r"))
        $Bodies.Add($(if ($Parts.Count -eq 2) { $Parts[1] } else { '' }))
    }
    $Overhead = ($Headers -join $Separator).Length + $Headers.Count
    $BodyBudget = [Math]::Max(0, $script:CodexUpstreamContextLimit - $Overhead)
    $BodyQuota = [Math]::Floor($BodyBudget / $Headers.Count)
    $BoundedEntries = [System.Collections.Generic.List[string]]::new()
    for ($Index = 0; $Index -lt $Headers.Count; $Index++) {
        $Body = $Bodies[$Index]
        if ($Body.Length -gt $BodyQuota) {
            $Body = $Body.Substring(0, $BodyQuota)
        }
        $BoundedEntries.Add($Headers[$Index] + "`n" + $Body)
    }
    return $BoundedEntries -join $Separator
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
        if ($PropertyNames -cnotcontains $Name) {
            return $null
        }
    }
    if ($Review.verdict -cnotin @('approved', 'changes_required')) {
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

function Test-CodexDispatchTimeline {
    param(
        [Parameter(Mandatory = $true)][AllowEmptyString()][string]$StartedAt,
        [Parameter(Mandatory = $true)][AllowEmptyString()][string]$CompletedAt,
        [AllowEmptyString()][string]$PreviousCompletedAt = ''
    )

    $StartedValue = [DateTimeOffset]::MinValue
    $CompletedValue = [DateTimeOffset]::MinValue
    $StartedValid = [DateTimeOffset]::TryParse($StartedAt, [ref]$StartedValue)
    $CompletedValid = [DateTimeOffset]::TryParse($CompletedAt, [ref]$CompletedValue)
    if (-not $StartedValid -or -not $CompletedValid) {
        return 'Dispatch timestamps must be nonblank and parseable.'
    }
    if ($CompletedValue -lt $StartedValue) {
        return 'Dispatch timestamp completion precedes its start.'
    }
    if (-not [string]::IsNullOrWhiteSpace($PreviousCompletedAt)) {
        $PreviousValue = [DateTimeOffset]::MinValue
        if (-not [DateTimeOffset]::TryParse($PreviousCompletedAt, [ref]$PreviousValue)) {
            return 'Previous dispatch timestamp is not parseable.'
        }
        if ($StartedValue -lt $PreviousValue) {
            return 'Dispatch timestamp evidence is not sequential.'
        }
    }
    return ''
}
