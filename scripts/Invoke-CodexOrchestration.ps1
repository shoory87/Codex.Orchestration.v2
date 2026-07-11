[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Workspace,
    [Parameter(Mandatory = $true)][AllowEmptyString()][string]$Route,
    [Parameter(Mandatory = $true)][string]$TaskPrompt,
    [Parameter(Mandatory = $true)][string]$OutputDirectory
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'CodexOrchestration.Session.ps1')
. (Join-Path $PSScriptRoot 'CodexOrchestration.Route.ps1')

$BaseRoute = @(Get-CodexBaseRoute -Route $Route)
if (Test-CodexPathTraversal -Path $OutputDirectory) {
    throw "Output directory path must not contain parent traversal: $OutputDirectory"
}
$WorkspacePath = (Resolve-Path -LiteralPath $Workspace).Path
$ContractSnapshots = @{}
foreach ($Role in $BaseRoute) {
    if (-not $ContractSnapshots.ContainsKey($Role)) {
        $ContractSnapshots[$Role] = Get-CodexRoleContract -Workspace $WorkspacePath -Role $Role
    }
}
$OutputPath = [System.IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Force -Path $OutputPath | Out-Null

$EventsPath = Get-CodexContainedPath -Root $OutputPath -Child (Join-Path $OutputPath 'events.jsonl') -Label 'Events'
$DiagnosticsPath = Get-CodexContainedPath -Root $OutputPath -Child (Join-Path $OutputPath 'diagnostics.log') -Label 'Diagnostics'
$FinalPath = Get-CodexContainedPath -Root $OutputPath -Child (Join-Path $OutputPath 'final.txt') -Label 'Final'
$DispatchesPath = Get-CodexContainedPath -Root $OutputPath -Child (Join-Path $OutputPath 'dispatches.jsonl') -Label 'Dispatches'
$SummaryPath = Get-CodexContainedPath -Root $OutputPath -Child (Join-Path $OutputPath 'route-summary.json') -Label 'Route summary'
$SchemaPath = Get-CodexContainedPath `
    -Root $WorkspacePath `
    -Child (Join-Path $WorkspacePath 'schemas\reviewer-output.schema.json') `
    -Label 'Reviewer schema'
if (-not (Test-Path -LiteralPath $SchemaPath -PathType Leaf)) {
    throw "Reviewer output schema is missing: $SchemaPath"
}

$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
foreach ($Path in @($EventsPath, $DiagnosticsPath, $FinalPath, $DispatchesPath, $SummaryPath)) {
    [System.IO.File]::WriteAllText($Path, '', $Utf8NoBom)
}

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
        foreach ($Line in Get-Content -Encoding UTF8 -LiteralPath $RoleResult.events) {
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
        foreach ($Line in Get-Content -Encoding UTF8 -LiteralPath $RoleResult.diagnostics) {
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
            source_rollout = $RoleResult.source_rollout
        }
        $DispatchWriter.WriteLine(($Dispatch | ConvertTo-Json -Depth 4 -Compress))
        $EventWriter.Flush()
        $DiagnosticWriter.Flush()
        $DispatchWriter.Flush()

        if (-not $RoleResult.valid) {
            $Failure = "Role session validation failed for $DispatchName."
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
        $RoleFinal = (Get-Content -Raw -Encoding UTF8 -LiteralPath $RoleResult.final).Trim()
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
[System.IO.File]::WriteAllText($FinalPath, $AggregateFinal, $Utf8NoBom)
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
[System.IO.File]::WriteAllText($SummaryPath, $SummaryJson + [Environment]::NewLine, $Utf8NoBom)
$Result | ConvertTo-Json -Depth 6 -Compress
