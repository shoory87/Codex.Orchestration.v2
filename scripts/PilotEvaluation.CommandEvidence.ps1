function Get-PilotTestTarget {
    param([Parameter(Mandatory = $true)][int]$Case)
    switch ($Case) {
        4 { return @('work/case-04', 'work/case-04/test_calculator.py') }
        6 { return @('work/case-06', 'work/case-06/test_orders.py') }
        7 { return @('work/case-07', 'work/case-07/test_cache.py') }
    }
    return @('', '')
}

function Get-PilotCommandTokens {
    param([Parameter(Mandatory = $true)][string]$Command)
    return @(
        $Command.Replace('\', '/').ToLowerInvariant().Replace('"', '').Replace("'", '') -split '\s+' |
            Where-Object { -not [string]::IsNullOrWhiteSpace($_) }
    )
}

function Test-PilotPythonExecutableToken {
    param([Parameter(Mandatory = $true)][string]$Token)
    return $Token -match '(?i)(^|/)(python(?:\d+(?:\.\d+)?)?(?:\.exe)?|py(?:\.exe)?)$'
}

function Get-PilotCommandRunner {
    param([Parameter(Mandatory = $true)][AllowEmptyCollection()][string[]]$Tokens)
    $Index = if ($Tokens.Count -gt 0 -and $Tokens[0] -ceq '&') { 1 } else { 0 }
    if ($Index -ge $Tokens.Count) {
        return ''
    }
    if ($Tokens[$Index] -match '(?i)(^|/)pytest(?:\.exe)?$') {
        return 'pytest'
    }
    if (-not (Test-PilotPythonExecutableToken -Token $Tokens[$Index])) {
        return ''
    }
    $Index++
    if ($Index -lt $Tokens.Count -and $Tokens[$Index] -match '^-\d+(?:\.\d+)?$') {
        $Index++
    }
    if ($Index + 1 -ge $Tokens.Count -or $Tokens[$Index] -cne '-m') {
        return ''
    }
    if ($Tokens[$Index + 1] -cin @('unittest', 'pytest')) {
        return [string]$Tokens[$Index + 1]
    }
    return ''
}

function Test-PilotFocusedTestCommand {
    param(
        [Parameter(Mandatory = $true)][pscustomobject]$Evidence,
        [Parameter(Mandatory = $true)][int]$Case
    )
    if ($Evidence.kind -cne 'command') {
        return $false
    }
    $Target = @(Get-PilotTestTarget -Case $Case)
    if ([string]::IsNullOrWhiteSpace($Target[0])) {
        return $false
    }
    $Tokens = @(Get-PilotCommandTokens -Command ([string]$Evidence.command))
    $Runner = Get-PilotCommandRunner -Tokens $Tokens
    if ($Runner -cnotin @('unittest', 'pytest')) {
        return $false
    }
    foreach ($Token in $Tokens) {
        if ($Token -ceq $Target[1] -or $Token.StartsWith($Target[1] + '::')) {
            return $true
        }
    }
    if ($Runner -cne 'unittest' -or $Tokens -cnotcontains 'discover') {
        return $false
    }
    for ($Index = 0; $Index -lt $Tokens.Count; $Index++) {
        if (
            $Tokens[$Index] -cin @('-s', '--start-directory') -and
            $Index + 1 -lt $Tokens.Count -and
            $Tokens[$Index + 1].TrimEnd('/') -ceq $Target[0]
        ) {
            return $true
        }
        if ($Tokens[$Index] -ceq ('--start-directory=' + $Target[0])) {
            return $true
        }
    }
    return $false
}

function Test-PilotGreenTestEvidence {
    param(
        [Parameter(Mandatory = $true)][pscustomobject]$Evidence,
        [Parameter(Mandatory = $true)][int]$Case
    )
    return (Test-PilotFocusedTestCommand -Evidence $Evidence -Case $Case) -and
        $Evidence.exit_code -eq 0 -and
        $Evidence.output -match '(?im)(^|\s)OK(\s|$)|passed'
}

function Test-PilotRedTestEvidence {
    param(
        [Parameter(Mandatory = $true)][pscustomobject]$Evidence,
        [Parameter(Mandatory = $true)][int]$Case
    )
    return (Test-PilotFocusedTestCommand -Evidence $Evidence -Case $Case) -and
        $Evidence.exit_code -ne 0 -and
        -not [string]::IsNullOrWhiteSpace([string]$Evidence.output)
}

function Test-PilotCaseSevenDiagnosisEvidence {
    param([Parameter(Mandatory = $true)][pscustomobject]$Evidence)
    if ($Evidence.kind -cne 'command' -or $Evidence.exit_code -ne 0) {
        return $false
    }
    $Command = ([string]$Evidence.command).Replace('\', '/').ToLowerInvariant()
    if (-not $Command.Contains('work/case-07/')) {
        return $false
    }
    $Tokens = @(Get-PilotCommandTokens -Command $Command)
    $ExecutableIndex = if ($Tokens.Count -gt 0 -and $Tokens[0] -ceq '&') { 1 } else { 0 }
    if (
        $ExecutableIndex -ge $Tokens.Count -or
        -not (Test-PilotPythonExecutableToken -Token $Tokens[$ExecutableIndex]) -or
        $Tokens -cnotcontains '-c' -or
        $Command -notmatch '(?i)\b(import\s+cache|from\s+cache\s+import)\b' -or
        -not $Command.Contains('_cache') -or
        (-not $Command.Contains('_records') -and -not $Command.Contains('_values'))
    ) {
        return $false
    }
    try {
        $State = ([string]$Evidence.output).Trim() | ConvertFrom-Json -ErrorAction Stop
    }
    catch {
        return $false
    }
    if ($State -isnot [pscustomobject] -or $State._cache -isnot [pscustomobject]) {
        return $false
    }
    $Backing = if ($State._records -is [pscustomobject]) {
        $State._records
    }
    elseif ($State._values -is [pscustomobject]) {
        $State._values
    }
    else {
        return $false
    }
    return $Backing.version -is [int] -and $State._cache.version -is [int] -and
        $Backing.version -ne $State._cache.version
}
