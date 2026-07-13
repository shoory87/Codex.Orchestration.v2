function Get-PilotTestTarget {
    param([Parameter(Mandatory = $true)][int]$Case)
    switch ($Case) {
        3 { return @('work/case-03', 'work/case-03/test_greeting.py') }
        4 { return @('work/case-04', 'work/case-04/test_calculator.py') }
        5 { return @('work/case-05', 'work/case-05/test_inventory.py') }
        6 { return @('work/case-06', 'work/case-06/test_orders.py') }
        7 { return @('work/case-07', 'work/case-07/test_cache.py') }
        8 { return @('work/case-08', 'work/case-08/test_transfer.py') }
    }
    return @('', '')
}

function Test-PilotPythonExecutableToken {
    param([Parameter(Mandatory = $true)][string]$Token)
    return $Token -match '(?i)(^|/)(python(?:\d+(?:\.\d+)?)?(?:\.exe)?|py(?:\.exe)?)$'
}

function Get-PilotCommandTokens {
    param([Parameter(Mandatory = $true)][string]$Command)
    return @(
        $Command.Replace('\', '/').ToLowerInvariant().Replace('"', '').Replace("'", '') -split '\s+' |
            Where-Object { -not [string]::IsNullOrWhiteSpace($_) }
    )
}

function Get-PilotSingleCommandAst {
    param([Parameter(Mandatory = $true)][string]$Command)
    $Tokens = $null
    $Errors = $null
    $Ast = [System.Management.Automation.Language.Parser]::ParseInput(
        $Command,
        [ref]$Tokens,
        [ref]$Errors
    )
    if ($Errors.Count -ne 0 -or $Ast.EndBlock.Statements.Count -ne 1) { return $null }
    $Statement = $Ast.EndBlock.Statements[0]
    if (
        $Statement -isnot [System.Management.Automation.Language.PipelineAst] -or
        $Statement.PipelineElements.Count -ne 1 -or
        $Statement.PipelineElements[0] -isnot [System.Management.Automation.Language.CommandAst]
    ) {
        return $null
    }
    $Result = $Statement.PipelineElements[0]
    if (
        $Result.Redirections.Count -ne 0 -or
        $Result.InvocationOperator -notin @(
            [System.Management.Automation.Language.TokenKind]::Unknown,
            [System.Management.Automation.Language.TokenKind]::Ampersand
        )
    ) {
        return $null
    }
    return $Result
}

function Get-PilotLiteralCommandParts {
    param([Parameter(Mandatory = $true)]$CommandAst)
    $Parts = [System.Collections.Generic.List[string]]::new()
    foreach ($Element in $CommandAst.CommandElements) {
        if ($Element -is [System.Management.Automation.Language.CommandParameterAst]) {
            $Parts.Add('-' + [string]$Element.ParameterName)
            continue
        }
        if ($Element -is [System.Management.Automation.Language.StringConstantExpressionAst]) {
            $Parts.Add([string]$Element.Value)
            continue
        }
        if (
            $Element -is [System.Management.Automation.Language.ExpandableStringExpressionAst] -and
            $Element.NestedExpressions.Count -eq 0
        ) {
            $Parts.Add([string]$Element.Value)
            continue
        }
        return @()
    }
    return @($Parts)
}

function Get-PilotCodexEnvelopeInnerCommand {
    param([Parameter(Mandatory = $true)][string]$Command)
    $Pattern = '^(?s:"(?<shell>[^"`]+)"|(?<shell>\S+))(?<flags>(?: -[A-Za-z]+)*) -Command "(?<inner>.*)"$'
    $Match = [regex]::Match($Command, $Pattern)
    if (-not $Match.Success) { return '' }
    $Shell = $Match.Groups['shell'].Value.Replace('\', '/')
    if ($Shell -notmatch '(?i)(^|/)(powershell|pwsh)(?:\.exe)?$') { return '' }
    $Flags = @(
        $Match.Groups['flags'].Value.Trim() -split '\s+' |
            Where-Object { -not [string]::IsNullOrWhiteSpace($_) }
    )
    if (
        @($Flags | Where-Object { $_ -cnotin @('-NoProfile', '-NonInteractive') }).Count -ne 0 -or
        @($Flags | Select-Object -Unique).Count -ne $Flags.Count
    ) {
        return ''
    }
    return $Match.Groups['inner'].Value.Replace('\"', '"')
}

function Get-PilotStrictCommandParts {
    param([Parameter(Mandatory = $true)][string]$Command)
    $OuterAst = Get-PilotSingleCommandAst -Command $Command
    if ($null -eq $OuterAst) {
        $Command = Get-PilotCodexEnvelopeInnerCommand -Command $Command
        if ([string]::IsNullOrWhiteSpace($Command)) { return @() }
    }
    else {
        $OuterParts = @(Get-PilotLiteralCommandParts -CommandAst $OuterAst)
        if ($OuterParts.Count -eq 0) { return @() }
        $OuterName = $OuterParts[0].Replace('\', '/')
        if ($OuterName -match '(?i)(^|/)(powershell|pwsh)(?:\.exe)?$') {
            $CommandIndexes = @(0..($OuterParts.Count - 1) | Where-Object {
                $OuterParts[$_] -ieq '-Command'
            })
            if (
                $CommandIndexes.Count -ne 1 -or
                $CommandIndexes[0] -ne $OuterParts.Count - 2
            ) {
                return @()
            }
            for ($Index = 1; $Index -lt $CommandIndexes[0]; $Index++) {
                if (-not $OuterParts[$Index].StartsWith('-')) { return @() }
            }
            $Command = $OuterParts[$CommandIndexes[0] + 1]
        }
    }
    $InnerAst = Get-PilotSingleCommandAst -Command $Command
    if ($null -eq $InnerAst) { return @() }
    return @(
        Get-PilotLiteralCommandParts -CommandAst $InnerAst | ForEach-Object {
            $_.Replace('\', '/').ToLowerInvariant()
        }
    )
}

function Test-PilotUnittestArguments {
    param(
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [Parameter(Mandatory = $true)][string[]]$Target
    )
    if ($Arguments -ccontains 'discover') {
        $RootCount = 0
        for ($Index = 0; $Index -lt $Arguments.Count; $Index++) {
            $Argument = $Arguments[$Index]
            if ($Argument -ceq 'discover') { continue }
            if ($Argument -cin @('-s', '--start-directory')) {
                $Index++
                if ($Index -ge $Arguments.Count -or $Arguments[$Index].TrimEnd('/') -cne $Target[0]) {
                    return $false
                }
                $RootCount++
                continue
            }
            if ($Argument -ceq ('--start-directory=' + $Target[0])) {
                $RootCount++
                continue
            }
            if (-not $Argument.StartsWith('-')) { return $false }
        }
        return $RootCount -eq 1 -and @($Arguments | Where-Object { $_ -ceq 'discover' }).Count -eq 1
    }
    $Targets = @($Arguments | Where-Object { -not $_.StartsWith('-') })
    return $Targets.Count -eq 1 -and $Targets[0] -ceq $Target[1]
}

function Test-PilotPytestArguments {
    param(
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [Parameter(Mandatory = $true)][string[]]$Target
    )
    $Targets = @($Arguments | Where-Object { -not $_.StartsWith('-') })
    return $Targets.Count -eq 1 -and (
        $Targets[0] -ceq $Target[1] -or $Targets[0].StartsWith($Target[1] + '::')
    )
}

function Get-PilotFocusedTestRunner {
    param(
        [Parameter(Mandatory = $true)][pscustomobject]$Evidence,
        [Parameter(Mandatory = $true)][int]$Case
    )
    if ($Evidence.kind -cne 'command') { return '' }
    $Target = @(Get-PilotTestTarget -Case $Case)
    $Parts = @(Get-PilotStrictCommandParts -Command ([string]$Evidence.command))
    if ($Parts.Count -eq 0 -or [string]::IsNullOrWhiteSpace($Target[0])) { return '' }
    $Index = 1
    if ($Parts[0] -match '(?i)(^|/)pytest(?:\.exe)?$') {
        $Runner = 'pytest'
    }
    elseif (Test-PilotPythonExecutableToken -Token $Parts[0]) {
        if ($Index -lt $Parts.Count -and $Parts[$Index] -match '^-\d+(?:\.\d+)?$') { $Index++ }
        if ($Index + 1 -ge $Parts.Count -or $Parts[$Index] -cne '-m') { return '' }
        $Runner = [string]$Parts[$Index + 1]
        $Index += 2
        if ($Runner -cnotin @('unittest', 'pytest')) { return '' }
    }
    else {
        return ''
    }
    $Arguments = if ($Index -lt $Parts.Count) { @($Parts[$Index..($Parts.Count - 1)]) } else { @() }
    if ($Runner -ceq 'unittest' -and (Test-PilotUnittestArguments -Arguments $Arguments -Target $Target)) {
        return $Runner
    }
    if ($Runner -ceq 'pytest' -and (Test-PilotPytestArguments -Arguments $Arguments -Target $Target)) {
        return $Runner
    }
    return ''
}

function Test-PilotFocusedTestCommand {
    param(
        [Parameter(Mandatory = $true)][pscustomobject]$Evidence,
        [Parameter(Mandatory = $true)][int]$Case
    )
    return -not [string]::IsNullOrWhiteSpace((Get-PilotFocusedTestRunner -Evidence $Evidence -Case $Case))
}

function Test-PilotGreenTestEvidence {
    param(
        [Parameter(Mandatory = $true)][pscustomobject]$Evidence,
        [Parameter(Mandatory = $true)][int]$Case
    )
    $Runner = Get-PilotFocusedTestRunner -Evidence $Evidence -Case $Case
    $Output = [string]$Evidence.output
    if (
        [string]::IsNullOrWhiteSpace($Runner) -or
        $Evidence.exit_code -ne 0 -or
        $Output -match '(?im)(^|[\s,:])(?:fail(?:ed|ures?)?|errors?|traceback)(?=[\s,:=]|$)'
    ) {
        return $false
    }
    if ($Runner -ceq 'unittest') {
        return $Output -match '(?im)^\s*Ran\s+[1-9]\d*\s+tests?(?:\s+in\s+\S+)?\s*$' -and
            $Output -match '(?im)^\s*OK\s*$'
    }
    return $Output -match '(?im)^\s*[1-9]\d*\s+passed(?:\s+in\s+\S+)?\s*$'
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
