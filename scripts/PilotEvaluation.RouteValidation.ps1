# Independently validate wrapper-owned route and dispatch evidence.
$script:PilotDispatchFields = @(
    'requested_role', 'agent_id', 'thread_id', 'model', 'reasoning_effort', 'sandbox',
    'started_at', 'completed_at', 'completion', 'exit_code', 'failure', 'source_rollout'
)

function Get-PilotRouteExpectedRoleTuples {
    param(
        [Parameter(Mandatory = $true)][string]$ProfileRoot,
        [Parameter(Mandatory = $true)][object]$ResolvedPilotRoleProfile
    )

    $CanonicalProfile = Resolve-PilotCanonicalRoleProfile `
        -Root $ProfileRoot `
        -ResolvedPilotRoleProfile $ResolvedPilotRoleProfile
    $Expected = @{}
    foreach ($Tuple in @($CanonicalProfile.tuples)) {
        if (
            $Tuple.role -isnot [string] -or
            $Tuple.model -isnot [string] -or
            $Tuple.reasoning_effort -isnot [string] -or
            [string]::IsNullOrWhiteSpace([string]$Tuple.role) -or
            [string]::IsNullOrWhiteSpace([string]$Tuple.model) -or
            [string]::IsNullOrWhiteSpace([string]$Tuple.reasoning_effort) -or
            $Tuple.role -cnotin $script:PilotProfileRoles -or
            $Expected.ContainsKey([string]$Tuple.role)
        ) {
            throw 'Route telemetry received an invalid resolved pilot role profile tuple.'
        }
        $Expected[[string]$Tuple.role] = @(
            [string]$Tuple.model,
            [string]$Tuple.reasoning_effort,
            (Get-CodexExpectedSandbox -Role ([string]$Tuple.role))
        )
    }
    foreach ($Role in $script:PilotProfileRoles) {
        if (-not $Expected.ContainsKey($Role)) {
            throw "Route telemetry resolved profile is missing role '$Role'."
        }
    }
    return $Expected
}

function Test-PilotStringArray {
    param(
        [AllowNull()]$Actual,
        [Parameter(Mandatory = $true)][string[]]$Expected
    )
    if ($Actual -isnot [System.Array] -or $Actual.Count -ne $Expected.Count) {
        return $false
    }
    for ($Index = 0; $Index -lt $Expected.Count; $Index++) {
        if ($Actual[$Index] -isnot [string] -or $Actual[$Index] -cne $Expected[$Index]) {
            return $false
        }
    }
    return $true
}

function Test-PilotPropertySet {
    param(
        [Parameter(Mandatory = $true)][pscustomobject]$Value,
        [Parameter(Mandatory = $true)][string[]]$Expected,
        [switch]$Exact
    )
    $Names = @($Value.PSObject.Properties.Name)
    if ($Exact -and $Names.Count -ne $Expected.Count) {
        return $false
    }
    foreach ($Name in $Expected) {
        if ($Names -cnotcontains $Name) {
            return $false
        }
    }
    return $true
}

function Test-PilotDispatches {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string[]]$ActualRoute,
        [Parameter(Mandatory = $true)][hashtable]$ExpectedRoleTuples,
        [Parameter(Mandatory = $true)][string]$SessionRoot,
        [Parameter(Mandatory = $true)]
        [AllowEmptyCollection()]
        [System.Collections.Generic.List[string]]$Errors
    )
    $Dispatches = [System.Collections.Generic.List[object]]::new()
    $LineNumber = 0
    foreach ($Line in Get-Content -Encoding UTF8 -LiteralPath $Path) {
        $LineNumber++
        if ([string]::IsNullOrWhiteSpace($Line)) {
            continue
        }
        try {
            $Dispatch = $Line | ConvertFrom-Json -ErrorAction Stop
        }
        catch {
            $Errors.Add("dispatch line $LineNumber is not JSON")
            continue
        }
        if ($Dispatch -isnot [pscustomobject]) {
            $Errors.Add("dispatch line $LineNumber is not an object")
            continue
        }
        $Dispatches.Add($Dispatch)
    }
    if ($Dispatches.Count -ne $ActualRoute.Count) {
        $Errors.Add('dispatch count does not match actual_route')
    }

    $ThreadIds = @{}
    $PreviousCompleted = [DateTimeOffset]::MinValue
    for ($Index = 0; $Index -lt $Dispatches.Count; $Index++) {
        $Dispatch = $Dispatches[$Index]
        if (-not (Test-PilotPropertySet -Value $Dispatch -Expected $script:PilotDispatchFields -Exact)) {
            $Errors.Add("dispatch $Index fields are invalid")
            continue
        }
        foreach ($Name in @(
            'requested_role', 'agent_id', 'thread_id', 'model', 'reasoning_effort', 'sandbox',
            'started_at', 'completed_at', 'completion', 'failure', 'source_rollout'
        )) {
            if ($Dispatch.$Name -isnot [string]) {
                $Errors.Add("dispatch $Index field $Name has the wrong type")
            }
        }
        if ($Dispatch.exit_code -isnot [int]) {
            $Errors.Add("dispatch $Index exit_code has the wrong type")
        }
        if ($Dispatch.requested_role -cne $ActualRoute[$Index]) {
            $Errors.Add("dispatch $Index role does not match actual_route")
        }
        $Role = [string]$Dispatch.requested_role
        if (-not $ExpectedRoleTuples.ContainsKey($Role)) {
            $Errors.Add("dispatch $Index role is unsupported")
        }
        else {
            $Tuple = $ExpectedRoleTuples[$Role]
            if (
                $Dispatch.model -cne $Tuple[0] -or
                $Dispatch.reasoning_effort -cne $Tuple[1] -or
                $Dispatch.sandbox -cne $Tuple[2]
            ) {
                $Errors.Add("dispatch $Index role tuple is invalid")
            }
        }
        if (
            [string]::IsNullOrWhiteSpace([string]$Dispatch.agent_id) -or
            [string]::IsNullOrWhiteSpace([string]$Dispatch.thread_id)
        ) {
            $Errors.Add("dispatch $Index identifiers must be nonblank")
        }
        elseif ($ThreadIds.ContainsKey([string]$Dispatch.thread_id)) {
            $Errors.Add("dispatch $Index thread_id is duplicated")
        }
        else {
            $ThreadIds[[string]$Dispatch.thread_id] = $true
        }
        if ($Dispatch.completion -cne 'task_complete' -or $Dispatch.exit_code -ne 0) {
            $Errors.Add("dispatch $Index did not complete successfully")
        }
        if ($Dispatch.failure -is [string] -and -not [string]::IsNullOrWhiteSpace($Dispatch.failure)) {
            $Errors.Add("dispatch $Index reports a failure")
        }
        Test-PilotRolloutEvidence `
            -Dispatch $Dispatch `
            -Index $Index `
            -SessionRoot $SessionRoot `
            -Errors $Errors
        $Started = [DateTimeOffset]::MinValue
        $Completed = [DateTimeOffset]::MinValue
        $StartedValid = [DateTimeOffset]::TryParse([string]$Dispatch.started_at, [ref]$Started)
        $CompletedValid = [DateTimeOffset]::TryParse([string]$Dispatch.completed_at, [ref]$Completed)
        if (-not $StartedValid -or -not $CompletedValid -or $Completed -lt $Started) {
            $Errors.Add("dispatch $Index timestamps are invalid")
        }
        elseif ($Index -gt 0 -and $Started -lt $PreviousCompleted) {
            $Errors.Add("dispatch $Index overlaps the previous dispatch")
        }
        $PreviousCompleted = $Completed
    }
}

function Test-PilotRouteTelemetry {
    param(
        [Parameter(Mandatory = $true)][string]$SummaryPath,
        [Parameter(Mandatory = $true)][string]$DispatchPath,
        [Parameter(Mandatory = $true)][string[]]$ExpectedRoute,
        [Parameter(Mandatory = $true)][object]$ResolvedPilotRoleProfile,
        [Parameter(Mandatory = $true)][string]$ProfileRoot,
        [Parameter(Mandatory = $true)][hashtable]$ExpectedArtifacts,
        [Parameter(Mandatory = $true)][string]$SessionRoot,
        [Parameter(Mandatory = $true)][string]$DiagnosticsPath
    )
    $Errors = [System.Collections.Generic.List[string]]::new()
    $RecoveryCount = 0
    $SummarySuccess = $false
    $ExpectedRoleTuples = $null
    try {
        $ExpectedRoleTuples = Get-PilotRouteExpectedRoleTuples `
            -ProfileRoot $ProfileRoot `
            -ResolvedPilotRoleProfile $ResolvedPilotRoleProfile
    }
    catch {
        $Errors.Add('route telemetry resolved pilot role profile is invalid')
    }
    if (-not (Test-Path -LiteralPath $SummaryPath -PathType Leaf)) {
        $Errors.Add('route summary is missing')
    }
    elseif (-not (Test-Path -LiteralPath $DispatchPath -PathType Leaf)) {
        $Errors.Add('dispatch telemetry is missing')
    }
    else {
        try {
            $Summary = Get-Content -Raw -Encoding UTF8 -LiteralPath $SummaryPath |
                ConvertFrom-Json -ErrorAction Stop
            if ($Summary -isnot [pscustomobject]) {
                $Errors.Add('route summary is not an object')
            }
            else {
                $Required = @(
                    'base_route', 'actual_route', 'recovery_count', 'success',
                    'events', 'diagnostics', 'final', 'dispatches', 'route_summary'
                )
                if (-not (Test-PilotPropertySet -Value $Summary -Expected $Required)) {
                    $Errors.Add('route summary fields are incomplete')
                }
                if ($Summary.success -isnot [bool]) {
                    $Errors.Add('route summary success has the wrong type')
                }
                else {
                    $SummarySuccess = [bool]$Summary.success
                }
                if ($Summary.recovery_count -isnot [int] -or $Summary.recovery_count -notin @(0, 1)) {
                    $Errors.Add('route summary recovery_count is invalid')
                }
                else {
                    $RecoveryCount = [int]$Summary.recovery_count
                }
                if (-not (Test-PilotStringArray -Actual $Summary.base_route -Expected $ExpectedRoute)) {
                    $Errors.Add('route summary base_route is invalid')
                }
                $AllowedActual = @($ExpectedRoute)
                if ($RecoveryCount -eq 1) {
                    $AllowedActual += @('worker', 'reviewer')
                }
                if (-not (Test-PilotStringArray -Actual $Summary.actual_route -Expected $AllowedActual)) {
                    $Errors.Add('route summary actual_route is invalid')
                }
                foreach ($Artifact in $ExpectedArtifacts.Keys) {
                    if ($Summary.$Artifact -isnot [string]) {
                        $Errors.Add("route summary $Artifact path has the wrong type")
                        continue
                    }
                    $ActualPath = [System.IO.Path]::GetFullPath([string]$Summary.$Artifact)
                    $ExpectedPath = [System.IO.Path]::GetFullPath([string]$ExpectedArtifacts[$Artifact])
                    if ($ActualPath -cne $ExpectedPath) {
                        $Errors.Add("route summary $Artifact path is invalid")
                    }
                }
                if ($null -ne $ExpectedRoleTuples) {
                    Test-PilotDispatches `
                        -Path $DispatchPath `
                        -ActualRoute $AllowedActual `
                        -ExpectedRoleTuples $ExpectedRoleTuples `
                        -SessionRoot $SessionRoot `
                        -Errors $Errors
                }
            }
        }
        catch {
            $Errors.Add('route summary could not be parsed or validated')
        }
    }
    foreach ($ErrorMessage in $Errors) {
        Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value "Wrapper telemetry invalid: $ErrorMessage."
    }
    return [pscustomobject]@{
        valid = $Errors.Count -eq 0
        recovery_count = $RecoveryCount
        success = $SummarySuccess
    }
}
