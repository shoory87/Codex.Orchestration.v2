function Get-PilotGeneratedFiles {
    param([Parameter(Mandatory = $true)][string]$Workspace)
    $Generated = @(& git -C $Workspace ls-files --others --ignored --exclude-standard)
    if ($LASTEXITCODE -ne 0) {
        return @('__git_inventory_failed__')
    }
    return @(
        $Generated |
            ForEach-Object { $_.Replace('\', '/') } |
            Sort-Object
    )
}

function Remove-PilotAllowedTransientFiles {
    param(
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][string[]]$Paths,
        [Parameter(Mandatory = $true)][int]$Case
    )
    $CasePrefix = 'work/case-{0:D2}/' -f $Case
    return @(
        foreach ($Path in $Paths) {
            $Allowed = $Case -ge 3 -and
                $Path.StartsWith($CasePrefix, [System.StringComparison]::Ordinal) -and
                $Path -match '/__pycache__/[^/]+\.pyc$'
            if (-not $Allowed) {
                $Path
            }
        }
    )
}

function Test-PilotExactPaths {
    param(
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][string[]]$Actual,
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][string[]]$Expected
    )
    if ($Actual.Count -ne $Expected.Count) {
        return $false
    }
    for ($Index = 0; $Index -lt $Expected.Count; $Index++) {
        if ($Actual[$Index] -cne $Expected[$Index]) {
            return $false
        }
    }
    return $true
}

function Test-PilotStaticImplementation {
    param(
        [Parameter(Mandatory = $true)][int]$Case,
        [Parameter(Mandatory = $true)][string]$CasePath
    )
    $Expected = switch ($Case) {
        3 { @('greeting.py', 'test_greeting.py') }
        4 { @('calculator.py', 'test_calculator.py') }
        5 { @('inventory/models.py', 'inventory/service.py', 'test_inventory.py') }
        6 { @('orders.py', 'test_orders.py') }
        7 { @('cache.py', 'test_cache.py') }
        8 { @('transfer.py', 'test_transfer.py') }
        default { return $false }
    }
    $PreviousErrorActionPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $Output = @(
            & python (Join-Path $PSScriptRoot 'pilot_static_validation.py') ([string]$Case) $CasePath 2>&1
        )
        $ExitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $PreviousErrorActionPreference
    }
    if ($ExitCode -ne 0) {
        return $false
    }
    try {
        $Manifest = ($Output -join [Environment]::NewLine) | ConvertFrom-Json -ErrorAction Stop
    }
    catch {
        return $false
    }
    if (
        $Manifest -isnot [pscustomobject] -or
        -not (Test-PilotPropertySet -Value $Manifest -Expected @('files') -Exact) -or
        $Manifest.files -isnot [System.Array] -or
        $Manifest.files.Count -ne $Expected.Count
    ) {
        return $false
    }
    for ($Index = 0; $Index -lt $Expected.Count; $Index++) {
        $Entry = $Manifest.files[$Index]
        if (
            $Entry -isnot [pscustomobject] -or
            -not (Test-PilotPropertySet `
                -Value $Entry `
                -Expected @('relative', 'resolved', 'size', 'sha256') `
                -Exact) -or
            $Entry.relative -cne $Expected[$Index] -or
            $Entry.resolved -isnot [string] -or
            $Entry.size -isnot [int] -or
            $Entry.sha256 -isnot [string]
        ) {
            return $false
        }
        $ExpectedPath = [System.IO.Path]::GetFullPath((Join-Path $CasePath $Expected[$Index]))
        if ($Entry.resolved -cne $ExpectedPath) {
            return $false
        }
        $Identity = Get-PilotLockedFileHash -Root $CasePath -Path $ExpectedPath -MaxBytes 65536
        if (
            $null -eq $Identity -or
            $Identity.resolved -cne $Entry.resolved -or
            $Identity.size -ne $Entry.size -or
            $Identity.sha256 -cne $Entry.sha256
        ) {
            return $false
        }
    }
    return $true
}

function Test-PilotCaseOne {
    param(
        [Parameter(Mandatory = $true)][AllowEmptyString()][string]$FinalContent,
        [Parameter(Mandatory = $true)][string]$FixturePath
    )
    try {
        $Actual = $FinalContent | ConvertFrom-Json -ErrorAction Stop
        $Expected = Get-Content -Raw -Encoding UTF8 -LiteralPath $FixturePath |
            ConvertFrom-Json -ErrorAction Stop
        return Test-PilotStringArray -Actual $Actual -Expected @($Expected)
    }
    catch {
        return $false
    }
}

function Test-PilotCaseTwo {
    param(
        [Parameter(Mandatory = $true)][string]$Workspace,
        [Parameter(Mandatory = $true)][AllowEmptyString()][string]$FinalContent
    )
    $Commits = @(& git -C $Workspace log --reverse '--format=%h %s')
    if ($LASTEXITCODE -ne 0 -or $Commits.Count -eq 0) {
        return $false
    }
    $Offset = 0
    foreach ($Commit in $Commits) {
        $Found = $FinalContent.IndexOf(
            [string]$Commit,
            $Offset,
            [System.StringComparison]::Ordinal
        )
        if ($Found -lt 0) {
            return $false
        }
        $Offset = $Found + ([string]$Commit).Length
    }
    $Lines = @(
        $FinalContent -split '\r?\n' |
            ForEach-Object { $_.Trim().ToLowerInvariant() } |
            Where-Object { -not [string]::IsNullOrWhiteSpace($_) }
    )
    return $Lines -ccontains 'worktree is clean.'
}

function Test-PilotImplementationCase {
    param(
        [Parameter(Mandatory = $true)][int]$Case,
        [Parameter(Mandatory = $true)][string]$CasePath,
        [Parameter(Mandatory = $true)][AllowEmptyString()][string]$FinalContent
    )
    $LowerFinal = $FinalContent.ToLowerInvariant()
    $StaticValid = Test-PilotStaticImplementation -Case $Case -CasePath $CasePath
    if ($Case -eq 8) {
        return $StaticValid -and $LowerFinal.Contains('remaining risk')
    }
    return $StaticValid
}

function Test-PilotCase {
    param(
        [Parameter(Mandatory = $true)][int]$Case,
        [Parameter(Mandatory = $true)][string]$Workspace,
        [Parameter(Mandatory = $true)][string]$FinalPath,
        [Parameter(Mandatory = $true)][string]$EventsPath,
        [Parameter(Mandatory = $true)][string]$FixtureDirectory,
        [Parameter(Mandatory = $true)][string]$DiagnosticsPath
    )
    $ExpectedPaths = switch ($Case) {
        1 { @() }
        2 { @() }
        3 { @('work/case-03/greeting.py', 'work/case-03/test_greeting.py') }
        4 { @('work/case-04/calculator.py', 'work/case-04/test_calculator.py') }
        5 { @('work/case-05/inventory/models.py', 'work/case-05/inventory/service.py', 'work/case-05/test_inventory.py') }
        6 { @('work/case-06/orders.py', 'work/case-06/test_orders.py') }
        7 { @('work/case-07/cache.py', 'work/case-07/test_cache.py') }
        8 { @('work/case-08/test_transfer.py', 'work/case-08/transfer.py') }
    }
    $GeneratedPaths = @(Get-PilotGeneratedFiles -Workspace $Workspace)
    $ActualPaths = @(Remove-PilotAllowedTransientFiles -Paths $GeneratedPaths -Case $Case)
    $Status = @(& git -C $Workspace status --porcelain --untracked-files=all)
    $GitValid = $LASTEXITCODE -eq 0 -and $Status.Count -eq 0
    $PathsValid = Test-PilotExactPaths -Actual $ActualPaths -Expected @($ExpectedPaths)
    $FinalContent = if (Test-Path -LiteralPath $FinalPath -PathType Leaf) {
        Get-Content -Raw -Encoding UTF8 -LiteralPath $FinalPath
    }
    else {
        ''
    }
    $SemanticValid = switch ($Case) {
        1 { Test-PilotCaseOne -FinalContent $FinalContent -FixturePath (Join-Path $FixtureDirectory '01-boundaries.json') }
        2 { Test-PilotCaseTwo -Workspace $Workspace -FinalContent $FinalContent }
        default {
            $CasePath = Join-Path $Workspace ('work\case-{0:D2}' -f $Case)
            Test-PilotImplementationCase -Case $Case -CasePath $CasePath -FinalContent $FinalContent
        }
    }
    $ProcessValid = Test-PilotProcessEvidence -Case $Case -EventsPath $EventsPath
    $GeneratedPathsAfter = @(Get-PilotGeneratedFiles -Workspace $Workspace)
    $StatusAfter = @(& git -C $Workspace status --porcelain --untracked-files=all)
    $ProbeStateValid = $LASTEXITCODE -eq 0 -and $StatusAfter.Count -eq 0 -and
        (Test-PilotExactPaths -Actual $GeneratedPathsAfter -Expected $GeneratedPaths)
    $Valid = $GitValid -and $PathsValid -and $SemanticValid -and $ProcessValid -and $ProbeStateValid
    if (-not $Valid) {
        Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value (
            "Case validation failed: git=$GitValid paths=$PathsValid semantics=$SemanticValid process=$ProcessValid probe=$ProbeStateValid."
        )
    }
    return [bool]$Valid
}
