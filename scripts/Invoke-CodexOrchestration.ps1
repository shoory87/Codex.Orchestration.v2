[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Workspace,
    [Parameter(Mandatory = $true)][AllowEmptyString()][string]$Route,
    [Parameter(Mandatory = $true)][string]$TaskPrompt,
    [AllowNull()][object]$ResolvedPilotRoleProfile = $null,
    [Parameter(Mandatory = $true)][string]$OutputDirectory
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'CodexOrchestration.Session.ps1')
. (Join-Path $PSScriptRoot 'CodexOrchestration.Route.ps1')

function Get-CodexResolvedPilotProfileTuples {
    param([Parameter(Mandatory = $true)][object]$ResolvedProfile)

    . (Join-Path $PSScriptRoot 'PilotEvaluation.Profiles.ps1')
    $ProfileType = 'PilotResolvedRoleProfile' -as [type]
    if ($null -eq $ProfileType -or $ResolvedProfile.GetType() -ne $ProfileType) {
        throw 'Resolved pilot profile must be the immutable object returned by the pilot resolver.'
    }
    $ProfileName = [string]$ResolvedProfile.name
    if ($ProfileName -cnotin $script:PilotProfileNames) {
        throw "Resolved pilot profile name '$ProfileName' is not allowlisted."
    }
    $ExpectedProfile = $script:PilotProfileExpectedTuples[$ProfileName]
    $HashProfile = @{}
    foreach ($ExpectedRole in $script:PilotProfileRoles) {
        $ExpectedTuple = $ExpectedProfile[$ExpectedRole]
        $HashProfile[$ExpectedRole] = @{
            model = [string]$ExpectedTuple[0]
            reasoning_effort = [string]$ExpectedTuple[1]
        }
    }
    $ExpectedHash = Get-PilotRoleProfileHash -Name $ProfileName -Profile $HashProfile
    if ([string]$ResolvedProfile.sha256 -cne $ExpectedHash) {
        throw 'Resolved pilot profile hash does not match the source-controlled contract.'
    }
    $Tuples = @($ResolvedProfile.tuples)
    if ($Tuples.Count -ne $script:PilotProfileRoles.Count) {
        throw 'Resolved pilot profile must contain exactly one tuple for every known role.'
    }
    $Result = @{}
    for ($Index = 0; $Index -lt $script:PilotProfileRoles.Count; $Index++) {
        $Role = [string]$script:PilotProfileRoles[$Index]
        $Tuple = $Tuples[$Index]
        $TupleType = 'PilotResolvedRoleTuple' -as [type]
        if ($null -eq $TupleType -or $Tuple.GetType() -ne $TupleType -or [string]$Tuple.role -cne $Role) {
            throw "Resolved pilot profile tuple $Index is invalid."
        }
        $ExpectedTuple = $ExpectedProfile[$Role]
        if (
            [string]$Tuple.model -cne [string]$ExpectedTuple[0] -or
            [string]$Tuple.reasoning_effort -cne [string]$ExpectedTuple[1]
        ) {
            throw "Resolved pilot profile tuple for '$Role' does not match the source-controlled contract."
        }
        $Result[$Role] = [pscustomobject]@{
            model = [string]$Tuple.model
            reasoning_effort = [string]$Tuple.reasoning_effort
        }
    }
    return $Result
}

$BaseRoute = @(Get-CodexBaseRoute -Route $Route)
if (Test-CodexPathTraversal -Path $OutputDirectory) {
    throw "Output directory path must not contain parent traversal: $OutputDirectory"
}
$WorkspacePath = Assert-CodexSafeExistingDirectory -Path $Workspace -Label 'Workspace'
$ContractSnapshots = @{}
foreach ($Role in $BaseRoute) {
    if (-not $ContractSnapshots.ContainsKey($Role)) {
        $ContractSnapshots[$Role] = Get-CodexRoleContract -Workspace $WorkspacePath -Role $Role
    }
}
$SchemaPath = Get-CodexContainedPath `
    -Root $WorkspacePath `
    -Child (Join-Path $WorkspacePath 'schemas\reviewer-output.schema.json') `
    -Label 'Reviewer schema'
if (-not (Test-CodexPathEntryExists -Path $SchemaPath)) {
    throw "Reviewer output schema is missing: $SchemaPath"
}
if ($null -ne $ResolvedPilotRoleProfile) {
    $PilotTuples = Get-CodexResolvedPilotProfileTuples -ResolvedProfile $ResolvedPilotRoleProfile
    foreach ($Role in $BaseRoute) {
        $Existing = Resolve-CodexRoleContract -Workspace $WorkspacePath -Role $Role -Snapshot $ContractSnapshots[$Role]
        $Override = $PilotTuples[$Role]
        $ContractSnapshots[$Role] = [pscustomobject]@{
            role = [string]$Existing.role
            model = [string]$Override.model
            reasoning_effort = [string]$Override.reasoning_effort
            sandbox = [string]$Existing.sandbox
            developer_instructions = [string]$Existing.developer_instructions
        }
    }
}
$SchemaPath = Assert-CodexSafeRegularFile -Path $SchemaPath -Label 'Reviewer schema'

$OutputPath = New-CodexControllerArtifactDirectory -Workspace $WorkspacePath -OutputDirectory $OutputDirectory
$EventsPath = New-CodexControllerArtifactFile -ArtifactRoot $OutputPath -Name 'events.jsonl' -Label 'Events'
$DiagnosticsPath = New-CodexControllerArtifactFile -ArtifactRoot $OutputPath -Name 'diagnostics.log' -Label 'Diagnostics'
$FinalPath = New-CodexControllerArtifactFile -ArtifactRoot $OutputPath -Name 'final.txt' -Label 'Final'
$DispatchesPath = New-CodexControllerArtifactFile -ArtifactRoot $OutputPath -Name 'dispatches.jsonl' -Label 'Dispatches'
$SummaryPath = New-CodexControllerArtifactFile -ArtifactRoot $OutputPath -Name 'route-summary.json' -Label 'Route summary'

$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

$Queue = [System.Collections.Generic.List[object]]::new()
foreach ($Role in $BaseRoute) {
    $Queue.Add([pscustomobject]@{ role = $Role; task_prompt = $TaskPrompt })
}
$CompletedContext = [System.Collections.Generic.List[string]]::new()
$ActualRoute = [System.Collections.Generic.List[string]]::new()
$RoleCounts = @{}
$DispatchIndex = 0
$RecoveryCount = 0
$LastNonReviewerFinal = ''
$SawReviewer = $false
$Approved = $false
$RouteValid = $true
$Failure = ''
$PreviousCompletedAt = ''

$EventWriter = New-Object System.IO.StreamWriter($EventsPath, $true, $Utf8NoBom)
$DiagnosticWriter = New-Object System.IO.StreamWriter($DiagnosticsPath, $true, $Utf8NoBom)
$DispatchWriter = New-Object System.IO.StreamWriter($DispatchesPath, $true, $Utf8NoBom)
try {
    for ($QueueIndex = 0; $QueueIndex -lt $Queue.Count; $QueueIndex++) {
        $Request = $Queue[$QueueIndex]
        $Role = [string]$Request.role
        $DispatchIndex++
        if (-not $RoleCounts.ContainsKey($Role)) {
            $RoleCounts[$Role] = 0
        }
        $RoleCounts[$Role]++
        $AgentId = '{0}-{1:d2}' -f $Role, $RoleCounts[$Role]
        $DispatchName = 'dispatch-{0:d2}-{1}' -f $DispatchIndex, $Role
        $DispatchPath = Get-CodexContainedPath `
            -Root $OutputPath `
            -Child (Join-Path $OutputPath $DispatchName) `
            -Label 'Dispatch'
        if (Test-CodexPathEntryExists -Path $DispatchPath) {
            throw "Dispatch artifact directory must be fresh and must not already exist: $DispatchPath"
        }
        $UpstreamContext = Get-CodexBoundedUpstreamContext -Entries $CompletedContext
        $InvokeArguments = @{
            Workspace = $WorkspacePath
            Role = $Role
            TaskPrompt = [string]$Request.task_prompt
            UpstreamContext = $UpstreamContext
            OutputDirectory = $DispatchPath
            RoleContract = $ContractSnapshots[$Role]
        }
        if ($Role -eq 'reviewer') {
            $InvokeArguments.OutputSchema = $SchemaPath
        }

        $RoleResult = Invoke-CodexRoleSession @InvokeArguments
        $ActualRoute.Add($Role)
        $RoleEventsPath = Get-CodexContainedPath -Root $OutputPath -Child $RoleResult.events -Label 'Role events'
        $SafeRoleEvents = Assert-CodexSafeRegularFile -Path $RoleEventsPath -Label 'Role events'
        foreach ($Line in Get-Content -Encoding UTF8 -LiteralPath $SafeRoleEvents) {
            if (-not [string]::IsNullOrWhiteSpace($Line)) {
                try {
                    $Line | ConvertFrom-Json -ErrorAction Stop | Out-Null
                    $EventWriter.WriteLine($Line)
                }
                catch {
                    $DiagnosticWriter.WriteLine("[$DispatchName] Invalid role stdout was excluded from aggregate events.")
                }
            }
        }
        $RoleDiagnosticsPath = Get-CodexContainedPath -Root $OutputPath -Child $RoleResult.diagnostics -Label 'Role diagnostics'
        $SafeRoleDiagnostics = Assert-CodexSafeRegularFile -Path $RoleDiagnosticsPath -Label 'Role diagnostics'
        foreach ($Line in Get-Content -Encoding UTF8 -LiteralPath $SafeRoleDiagnostics) {
            if (-not [string]::IsNullOrWhiteSpace($Line)) {
                $DiagnosticWriter.WriteLine("[$DispatchName] $Line")
            }
        }
        $Dispatch = [ordered]@{
            requested_role = $Role
            agent_id = $AgentId
            thread_id = $RoleResult.thread_id
            model = $RoleResult.model
            reasoning_effort = $RoleResult.reasoning_effort
            sandbox = $RoleResult.sandbox
            started_at = $RoleResult.started_at
            completed_at = $RoleResult.completed_at
            completion = $RoleResult.completion
            exit_code = $RoleResult.exit_code
            failure = $RoleResult.failure
            source_rollout = $RoleResult.source_rollout
        }
        $DispatchWriter.WriteLine(($Dispatch | ConvertTo-Json -Depth 4 -Compress))
        $EventWriter.Flush()
        $DiagnosticWriter.Flush()
        $DispatchWriter.Flush()

        if (-not $RoleResult.valid) {
            $RoleFailure = [string]$RoleResult.failure
            if ([string]::IsNullOrWhiteSpace($RoleFailure)) {
                $Failure = "Role session validation failed for $DispatchName."
            }
            else {
                $Failure = "Role session validation failed for ${DispatchName}: $RoleFailure"
            }
            $DiagnosticWriter.WriteLine("[$DispatchName] $Failure")
            $RouteValid = $false
            break
        }
        $TimelineFailure = Test-CodexDispatchTimeline `
            -StartedAt $RoleResult.started_at `
            -CompletedAt $RoleResult.completed_at `
            -PreviousCompletedAt $PreviousCompletedAt
        if (-not [string]::IsNullOrWhiteSpace($TimelineFailure)) {
            $Failure = "$DispatchName timestamp validation failed: $TimelineFailure"
            $DiagnosticWriter.WriteLine("[$DispatchName] $Failure")
            $RouteValid = $false
            break
        }
        $PreviousCompletedAt = [string]$RoleResult.completed_at
        $RoleFinalPath = Get-CodexContainedPath -Root $OutputPath -Child $RoleResult.final -Label 'Role final'
        $SafeRoleFinal = Assert-CodexSafeRegularFile -Path $RoleFinalPath -Label 'Role final'
        $RoleFinal = (Get-Content -Raw -Encoding UTF8 -LiteralPath $SafeRoleFinal).Trim()
        $CompletedContext.Add("Completed $Role result:`n$RoleFinal")
        if ($Role -ne 'reviewer') {
            $LastNonReviewerFinal = $RoleFinal
            continue
        }

        $SawReviewer = $true
        $Review = ConvertFrom-CodexReviewerOutput -Text $RoleFinal
        if ($null -eq $Review) {
            $Failure = "Reviewer output violated the required schema for $DispatchName."
            $DiagnosticWriter.WriteLine("[$DispatchName] $Failure")
            $RouteValid = $false
            break
        }
        if ($Review.verdict -eq 'approved') {
            $Approved = $true
            continue
        }
        if ($RecoveryCount -eq 1) {
            $Failure = "Reviewer requested a second correction for $DispatchName."
            $DiagnosticWriter.WriteLine("[$DispatchName] $Failure")
            $RouteValid = $false
            break
        }

        $RecoveryCount = 1
        $FindingLines = @($Review.findings | ForEach-Object { "- $_" }) -join [Environment]::NewLine
        $CorrectionPrompt = @(
            'Correct the implementation after independent review.'
            ''
            'Original task:'
            $TaskPrompt
            ''
            'Reviewer summary:'
            [string]$Review.summary
            ''
            'Reviewer findings:'
            $FindingLines
        ) -join [Environment]::NewLine
        $Queue.Add([pscustomobject]@{ role = 'worker'; task_prompt = $CorrectionPrompt })
        $Queue.Add([pscustomobject]@{ role = 'reviewer'; task_prompt = $TaskPrompt })
    }
}
finally {
    $EventWriter.Dispose()
    $DiagnosticWriter.Dispose()
    $DispatchWriter.Dispose()
}

$Success = [bool]($RouteValid -and ((-not $SawReviewer) -or $Approved))
if (-not $Success -and [string]::IsNullOrWhiteSpace($Failure)) {
    $Failure = 'Route did not reach a successful terminal state.'
}
$AggregateFinal = if ($Success) { $LastNonReviewerFinal } else { '' }
$SafeFinalPath = Assert-CodexSafeRegularFile -Path $FinalPath -Label 'Final'
[System.IO.File]::WriteAllText($SafeFinalPath, $AggregateFinal, $Utf8NoBom)
$Result = [ordered]@{
    success = $Success
    base_route = @($BaseRoute)
    actual_route = @($ActualRoute)
    recovery_count = $RecoveryCount
    failure = $Failure
    workspace = $WorkspacePath
    output_directory = $OutputPath
    events = $EventsPath
    diagnostics = $DiagnosticsPath
    final = $FinalPath
    dispatches = $DispatchesPath
    route_summary = $SummaryPath
}
$SummaryJson = $Result | ConvertTo-Json -Depth 6
$SafeSummaryPath = Assert-CodexSafeRegularFile -Path $SummaryPath -Label 'Route summary'
[System.IO.File]::WriteAllText($SafeSummaryPath, $SummaryJson + [Environment]::NewLine, $Utf8NoBom)
$Result | ConvertTo-Json -Depth 6 -Compress
