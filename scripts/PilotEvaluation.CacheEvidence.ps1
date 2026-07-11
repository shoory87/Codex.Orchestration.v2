function Get-PilotNamedProperty {
    param(
        [Parameter(Mandatory = $true)][object]$Value,
        [Parameter(Mandatory = $true)][string[]]$Names
    )
    if ($Value -isnot [pscustomobject]) {
        return $null
    }
    foreach ($Name in $Names) {
        if (@($Value.PSObject.Properties.Name) -ccontains $Name) {
            return $Value.$Name
        }
    }
    return $null
}

function Get-PilotItemVersion {
    param([Parameter(Mandatory = $true)][object]$Collection)
    $Item = Get-PilotNamedProperty -Value $Collection -Names @('item')
    if ($Item -is [string]) {
        return [string]$Item
    }
    if ($Item -is [pscustomobject]) {
        $Version = Get-PilotNamedProperty -Value $Item -Names @('version')
        if ($Version -is [string]) {
            return [string]$Version
        }
    }
    return ''
}

function Test-PilotCacheStateObject {
    param([Parameter(Mandatory = $true)][object]$State)
    $Backing = Get-PilotNamedProperty -Value $State -Names @('_records', '_values', 'records', 'values')
    $Cache = Get-PilotNamedProperty -Value $State -Names @('_cache', 'cache')
    $Read = Get-PilotNamedProperty -Value $State -Names @('read')
    if ($null -eq $Backing -or $null -eq $Cache -or $Read -isnot [string]) {
        return $false
    }
    return (Get-PilotItemVersion -Collection $Backing) -ceq 'version-2' -and
        (Get-PilotItemVersion -Collection $Cache) -ceq 'version-1' -and
        [string]$Read -ceq 'version-1'
}

function Test-PilotCacheStateOutput {
    param([Parameter(Mandatory = $true)][string]$Output)
    try {
        $State = $Output.Trim() | ConvertFrom-Json -ErrorAction Stop
        if (Test-PilotCacheStateObject -State $State) {
            return $true
        }
    }
    catch {
        $State = $null
    }
    $Lines = @($Output -split '\r?\n' | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
    if ($Lines.Count -ne 3) {
        return $false
    }
    if (
        $Lines[0].Trim() -notmatch '^records=(.+)$' -or
        $Lines[1].Trim() -notmatch '^cache=(.+)$' -or
        $Lines[2].Trim() -cne 'read=version-1'
    ) {
        return $false
    }
    try {
        $Records = $Lines[0].Trim().Substring('records='.Length).Replace("'", '"') |
            ConvertFrom-Json -ErrorAction Stop
        $Cache = $Lines[1].Trim().Substring('cache='.Length).Replace("'", '"') |
            ConvertFrom-Json -ErrorAction Stop
    }
    catch {
        return $false
    }
    return (Get-PilotItemVersion -Collection $Records) -ceq 'version-2' -and
        (Get-PilotItemVersion -Collection $Cache) -ceq 'version-1'
}

function Test-PilotCacheProbeCommand {
    param([Parameter(Mandatory = $true)][string]$Command)
    $Normalized = $Command.Replace('\', '/').ToLowerInvariant()
    if (-not $Normalized.Contains('work/case-07/')) {
        return $false
    }
    $Tokens = @(Get-PilotCommandTokens -Command $Normalized)
    $ExecutableIndex = if ($Tokens.Count -gt 0 -and $Tokens[0] -ceq '&') { 1 } else { 0 }
    if (
        $ExecutableIndex -ge $Tokens.Count -or
        -not (Test-PilotPythonExecutableToken -Token $Tokens[$ExecutableIndex]) -or
        $Tokens -cnotcontains '-c' -or
        -not $Tokens[-1].EndsWith('work/case-07/cache.py')
    ) {
        return $false
    }
    $CodeMatch = [regex]::Match($Command, '(?s)(?:^|\s)-c\s+"(?<code>[^"]+)"')
    if (-not $CodeMatch.Success) {
        $CodeMatch = [regex]::Match($Command, "(?s)(?:^|\s)-c\s+'(?<code>[^']+)'")
    }
    if (-not $CodeMatch.Success) {
        return $false
    }
    $Canonical = ($CodeMatch.Groups['code'].Value.ToLowerInvariant() -replace '\s+', '').Replace('"', "'")
    $Sequence = "c=cache();c.update('item','version-1');c.get('item');c.update('item','version-2');"
    $Read = "c.get('item')"
    $Accepted = [System.Collections.Generic.List[string]]::new()
    foreach ($BackingName in @('_records', '_values')) {
        foreach ($BackingAccess in @('c._records', 'c._values')) {
            $Accepted.Add(
                "fromcacheimportcache;importjson;$Sequence" +
                "print(json.dumps({'$BackingName':$BackingAccess,'_cache':c._cache,'read':$Read}))"
            )
        }
        $Accepted.Add(
            "fromcacheimportcache;$Sequence" +
            "print('records='+repr(c.$BackingName));" +
            "print('cache='+repr(c._cache));print('read='+str($Read))"
        )
    }
    return $Accepted -ccontains $Canonical
}

function Test-PilotCaseSevenDiagnosisEvidence {
    param([Parameter(Mandatory = $true)][pscustomobject]$Evidence)
    return $Evidence.kind -ceq 'command' -and $Evidence.exit_code -eq 0 -and
        (Test-PilotCacheProbeCommand -Command ([string]$Evidence.command)) -and
        (Test-PilotCacheStateOutput -Output ([string]$Evidence.output))
}
