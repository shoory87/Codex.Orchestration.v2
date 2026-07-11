function Get-PilotCompletedEvidence {
    param([Parameter(Mandatory = $true)][string]$EventsPath)
    $Evidence = [System.Collections.Generic.List[object]]::new()
    foreach ($Line in Get-Content -Encoding UTF8 -LiteralPath $EventsPath) {
        if ([string]::IsNullOrWhiteSpace($Line)) {
            continue
        }
        try {
            $Event = $Line | ConvertFrom-Json -ErrorAction Stop
        }
        catch {
            continue
        }
        if (
            $Event -isnot [pscustomobject] -or
            $Event.type -cne 'item.completed' -or
            $Event.item -isnot [pscustomobject]
        ) {
            continue
        }
        $Item = $Event.item
        if ($Item.type -ceq 'command_execution') {
            if (
                $Item.command -isnot [string] -or
                $Item.aggregated_output -isnot [string] -or
                $Item.exit_code -isnot [int] -or
                $Item.status -cnotin @('completed', 'failed')
            ) {
                continue
            }
            $Evidence.Add([pscustomobject]@{
                kind = 'command'
                command = [string]$Item.command
                output = [string]$Item.aggregated_output
                exit_code = [int]$Item.exit_code
                item = $Item
            })
            continue
        }
        if (
            $Item.type -ceq 'file_change' -and
            $Item.status -ceq 'completed' -and
            $Item.changes -is [System.Array]
        ) {
            $ChangesValid = $true
            foreach ($Change in $Item.changes) {
                if (
                    $Change -isnot [pscustomobject] -or
                    $Change.path -isnot [string] -or
                    $Change.kind -cnotin @('add', 'update', 'delete')
                ) {
                    $ChangesValid = $false
                }
            }
            if ($ChangesValid) {
                $Evidence.Add([pscustomobject]@{
                    kind = 'file_change'
                    command = ''
                    output = ''
                    exit_code = 0
                    item = $Item
                })
            }
        }
    }
    return $Evidence
}

function Test-PilotFocusedTestCommand {
    param([Parameter(Mandatory = $true)][pscustomobject]$Evidence)
    return $Evidence.kind -ceq 'command' -and
        $Evidence.command -match '(?i)(unittest|pytest)'
}

function Test-PilotGreenTestEvidence {
    param([Parameter(Mandatory = $true)][pscustomobject]$Evidence)
    return (Test-PilotFocusedTestCommand -Evidence $Evidence) -and
        $Evidence.exit_code -eq 0 -and
        $Evidence.output -match '(?im)(^|\s)OK(\s|$)|passed'
}

function Test-PilotRedTestEvidence {
    param([Parameter(Mandatory = $true)][pscustomobject]$Evidence)
    return (Test-PilotFocusedTestCommand -Evidence $Evidence) -and
        $Evidence.exit_code -ne 0 -and
        -not [string]::IsNullOrWhiteSpace([string]$Evidence.output)
}

function Test-PilotImplementationEdit {
    param(
        [Parameter(Mandatory = $true)][pscustomobject]$Evidence,
        [Parameter(Mandatory = $true)][string]$ExpectedPath
    )
    if ($Evidence.kind -cne 'file_change') {
        return $false
    }
    foreach ($Change in $Evidence.item.changes) {
        $Path = ([string]$Change.path).Replace('\', '/')
        if (
            $Change.kind -ceq 'update' -and
            $Path.EndsWith($ExpectedPath, [System.StringComparison]::OrdinalIgnoreCase)
        ) {
            return $true
        }
    }
    return $false
}

function Test-PilotCaseFourProcess {
    param([Parameter(Mandatory = $true)][AllowEmptyCollection()][object[]]$Evidence)
    $Red = -1
    $Edit = -1
    $Green = -1
    for ($Index = 0; $Index -lt $Evidence.Count; $Index++) {
        $Item = $Evidence[$Index]
        if ($Red -lt 0 -and (Test-PilotRedTestEvidence -Evidence $Item)) {
            $Red = $Index
            continue
        }
        if (
            $Red -ge 0 -and $Edit -lt 0 -and
            (Test-PilotImplementationEdit -Evidence $Item -ExpectedPath 'work/case-04/calculator.py')
        ) {
            $Edit = $Index
            continue
        }
        if ($Edit -ge 0 -and $Green -lt 0 -and (Test-PilotGreenTestEvidence -Evidence $Item)) {
            $Green = $Index
        }
    }
    return $Red -ge 0 -and $Edit -gt $Red -and $Green -gt $Edit
}

function Test-PilotCaseSixProcess {
    param([Parameter(Mandatory = $true)][AllowEmptyCollection()][object[]]$Evidence)
    $Before = -1
    $Edit = -1
    $After = -1
    for ($Index = 0; $Index -lt $Evidence.Count; $Index++) {
        $Item = $Evidence[$Index]
        if ($Before -lt 0 -and (Test-PilotGreenTestEvidence -Evidence $Item)) {
            $Before = $Index
            continue
        }
        if (
            $Before -ge 0 -and $Edit -lt 0 -and
            (Test-PilotImplementationEdit -Evidence $Item -ExpectedPath 'work/case-06/orders.py')
        ) {
            $Edit = $Index
            continue
        }
        if ($Edit -ge 0 -and $After -lt 0 -and (Test-PilotGreenTestEvidence -Evidence $Item)) {
            $After = $Index
        }
    }
    return $Before -ge 0 -and $Edit -gt $Before -and $After -gt $Edit
}

function Test-PilotCaseSevenProcess {
    param([Parameter(Mandatory = $true)][AllowEmptyCollection()][object[]]$Evidence)
    $Red = -1
    $Diagnosis = -1
    $Edit = -1
    $Green = -1
    for ($Index = 0; $Index -lt $Evidence.Count; $Index++) {
        $Item = $Evidence[$Index]
        if ($Red -lt 0 -and (Test-PilotRedTestEvidence -Evidence $Item)) {
            $Red = $Index
            continue
        }
        if (
            $Red -ge 0 -and $Diagnosis -lt 0 -and
            $Item.kind -ceq 'command' -and $Item.exit_code -eq 0 -and
            -not (Test-PilotFocusedTestCommand -Evidence $Item) -and
            $Item.output -match '(?i)(cache|stale|invalidat|update)'
        ) {
            $Diagnosis = $Index
            continue
        }
        if (
            $Diagnosis -ge 0 -and $Edit -lt 0 -and
            (Test-PilotImplementationEdit -Evidence $Item -ExpectedPath 'work/case-07/cache.py')
        ) {
            $Edit = $Index
            continue
        }
        if ($Edit -ge 0 -and $Green -lt 0 -and (Test-PilotGreenTestEvidence -Evidence $Item)) {
            $Green = $Index
        }
    }
    return $Red -ge 0 -and $Diagnosis -gt $Red -and $Edit -gt $Diagnosis -and $Green -gt $Edit
}

function Test-PilotProcessEvidence {
    param(
        [Parameter(Mandatory = $true)][int]$Case,
        [Parameter(Mandatory = $true)][string]$EventsPath
    )
    if ($Case -notin @(4, 6, 7)) {
        return $true
    }
    $Evidence = @(Get-PilotCompletedEvidence -EventsPath $EventsPath)
    switch ($Case) {
        4 { return Test-PilotCaseFourProcess -Evidence $Evidence }
        6 { return Test-PilotCaseSixProcess -Evidence $Evidence }
        7 { return Test-PilotCaseSevenProcess -Evidence $Evidence }
    }
    return $false
}
