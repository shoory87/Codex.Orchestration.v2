function Get-PilotStaticRelativePaths {
    param([Parameter(Mandatory = $true)][int]$Case)
    switch ($Case) {
        3 { return @('greeting.py', 'test_greeting.py') }
        4 { return @('calculator.py', 'test_calculator.py') }
        5 { return @('inventory/models.py', 'inventory/service.py', 'test_inventory.py') }
        6 { return @('orders.py', 'test_orders.py') }
        7 { return @('cache.py', 'test_cache.py') }
        8 { return @('transfer.py', 'test_transfer.py') }
    }
    return @()
}

function Test-PilotStaticImplementation {
    param(
        [Parameter(Mandatory = $true)][int]$Case,
        [Parameter(Mandatory = $true)][string]$CasePath,
        [Parameter(Mandatory = $true)][string]$PythonExecutable,
        [Parameter(Mandatory = $true)][object[]]$Leases
    )
    $Expected = @(Get-PilotStaticRelativePaths -Case $Case)
    if ($Expected.Count -eq 0 -or $Leases.Count -ne $Expected.Count) { return $false }
    $PreviousErrorActionPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        Push-Location -LiteralPath $PSScriptRoot
        try {
            $ValidationScript = Join-Path $PSScriptRoot 'pilot_static_validation.py'
            $Bootstrap = (
                "import runpy, sys; " +
                "script = sys.argv[1]; " +
                "sys.path.insert(0, sys.argv[2]); " +
                "sys.argv = [script, *sys.argv[3:]]; " +
                "runpy.run_path(script, run_name='__main__')"
            )
            $Output = @(
                & $PythonExecutable -I -c $Bootstrap $ValidationScript $PSScriptRoot ([string]$Case) $CasePath 2>&1
            )
            $ExitCode = $LASTEXITCODE
        }
        finally {
            Pop-Location
        }
    }
    finally {
        $ErrorActionPreference = $PreviousErrorActionPreference
    }
    if ($ExitCode -ne 0) { return $false }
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
        if ($Entry.resolved -cne $ExpectedPath) { return $false }
        $Identity = Get-PilotLeaseHash -Root $CasePath -Lease $Leases[$Index]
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

function Test-PilotImplementationCase {
    param(
        [Parameter(Mandatory = $true)][int]$Case,
        [Parameter(Mandatory = $true)][string]$CasePath,
        [Parameter(Mandatory = $true)][string]$PythonExecutable,
        [Parameter(Mandatory = $true)][AllowEmptyString()][string]$FinalContent,
        [Parameter(Mandatory = $true)][object[]]$Leases
    )
    $StaticValid = Test-PilotStaticImplementation `
        -Case $Case `
        -CasePath $CasePath `
        -PythonExecutable $PythonExecutable `
        -Leases $Leases
    return $StaticValid -and ($Case -ne 8 -or $FinalContent.ToLowerInvariant().Contains('remaining risk'))
}
