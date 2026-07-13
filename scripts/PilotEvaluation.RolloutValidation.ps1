function Test-PilotRolloutEvidence {
    param(
        [Parameter(Mandatory = $true)][pscustomobject]$Dispatch,
        [Parameter(Mandatory = $true)][int]$Index,
        [Parameter(Mandatory = $true)][string]$SessionRoot,
        [Parameter(Mandatory = $true)]
        [AllowEmptyCollection()]
        [System.Collections.Generic.List[string]]$Errors
    )
    $Result = Read-PilotRolloutEvidence `
        -Path ([string]$Dispatch.source_rollout) `
        -SessionRoot $SessionRoot `
        -Dispatch $Dispatch
    if (-not $Result.valid) {
        $Errors.Add("dispatch $Index $($Result.error)")
    }
}
