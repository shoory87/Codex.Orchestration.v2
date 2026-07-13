function Test-PilotCacheStateOutput {
    param([Parameter(Mandatory = $true)][string]$Output)
    try {
        $State = $Output.Trim() | ConvertFrom-Json -ErrorAction Stop
    }
    catch {
        return $false
    }
    if ($State -isnot [pscustomobject]) { return $false }
    $Names = @($State.PSObject.Properties.Name)
    if (
        $Names.Count -ne 3 -or
        $Names -cnotcontains '_records' -or
        $Names -cnotcontains '_cache' -or
        $Names -cnotcontains 'read' -or
        $State._records -isnot [pscustomobject] -or
        $State._cache -isnot [pscustomobject]
    ) {
        return $false
    }
    $RecordNames = @($State._records.PSObject.Properties.Name)
    $CacheNames = @($State._cache.PSObject.Properties.Name)
    return $RecordNames.Count -eq 1 -and $RecordNames[0] -ceq 'item' -and
        $CacheNames.Count -eq 1 -and $CacheNames[0] -ceq 'item' -and
        $State._records.item -is [string] -and $State._records.item -ceq 'version-2' -and
        $State._cache.item -is [string] -and $State._cache.item -ceq 'version-1' -and
        $State.read -is [string] -and $State.read -ceq 'version-1'
}

function Get-PilotCapturedCacheProbeParts {
    param([Parameter(Mandatory = $true)][string]$Command)
    $Pattern = '^(?:"(?<shell>[^"`]+)"|(?<shell>\S+))' +
        '(?<flags>(?: -[A-Za-z]+)*) -Command "(?:& ''(?<quoted_python>[^''`]+)''|& \\"(?<escaped_python>[^"`]+)\\"|(?<direct_python>[^ "`]+)) -c ' +
        '\\"(?<code>[^"\\`]+)\\""$'
    $Match = [regex]::Match($Command, $Pattern)
    if (-not $Match.Success) {
        return @()
    }
    $Shell = $Match.Groups['shell'].Value.Replace('\', '/')
    if ($Shell -notmatch '(?i)(^|/)(?:powershell|pwsh)\.exe$') {
        return @()
    }
    $Flags = @(
        $Match.Groups['flags'].Value.Trim() -split '\s+' |
            Where-Object { -not [string]::IsNullOrWhiteSpace($_) }
    )
    if (
        @($Flags | Where-Object { $_ -cnotin @('-NoProfile', '-NonInteractive') }).Count -ne 0 -or
        @($Flags | Select-Object -Unique).Count -ne $Flags.Count
    ) {
        return @()
    }
    $Python = if ($Match.Groups['quoted_python'].Success) {
        $Match.Groups['quoted_python'].Value
    }
    elseif ($Match.Groups['escaped_python'].Success) {
        $Match.Groups['escaped_python'].Value
    }
    else {
        $Match.Groups['direct_python'].Value
    }
    return @(
        $Python.Replace('\', '/').ToLowerInvariant(),
        '-c',
        $Match.Groups['code'].Value.ToLowerInvariant()
    )
}

function Test-PilotCacheProbeCommand {
    param([Parameter(Mandatory = $true)][string]$Command)
    $Parts = @(Get-PilotCapturedCacheProbeParts -Command $Command)
    if ($Parts.Count -eq 0) {
        if (
            $Command.TrimStart() -match
                '(?i)^(?:"[^"`]*(?:powershell|pwsh)\.exe"|(?:\S+[\\/])?(?:powershell|pwsh)(?:\.exe)?)(?:\s|$)'
        ) {
            return $false
        }
        $Parts = @(Get-PilotStrictCommandParts -Command $Command)
    }
    if (
        $Parts.Count -ne 3 -or
        -not (Test-PilotPythonExecutableToken -Token $Parts[0]) -or
        $Parts[1] -cne '-c'
    ) {
        return $false
    }
    $Canonical = "import json,sys;sys.path.insert(0,'work/case-07');from cache import cache;" +
        "c=cache();c.update('item','version-1');c.get('item');c.update('item','version-2');" +
        "print(json.dumps({'_records':c._records,'_cache':c._cache,'read':c.get('item')}))"
    return $Parts[2] -ceq $Canonical
}

function Test-PilotCaseSevenDiagnosisEvidence {
    param([Parameter(Mandatory = $true)][pscustomobject]$Evidence)
    return $Evidence.kind -ceq 'command' -and $Evidence.exit_code -eq 0 -and
        (Test-PilotCacheProbeCommand -Command ([string]$Evidence.command)) -and
        (Test-PilotCacheStateOutput -Output ([string]$Evidence.output))
}
