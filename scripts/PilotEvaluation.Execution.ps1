function Get-PilotSourceState {
    param([Parameter(Mandatory = $true)][string]$Root)

    $Status = @(& git -C $Root status --porcelain)
    if ($LASTEXITCODE -ne 0) {
        throw 'Unable to inspect source Git status.'
    }
    $Commit = @(& git -C $Root rev-parse --verify HEAD)
    if ($LASTEXITCODE -ne 0 -or $Commit.Count -ne 1 -or $Commit[0] -notmatch '^[0-9a-f]{40}$') {
        throw 'Unable to determine the source commit SHA.'
    }
    return [pscustomobject]@{
        dirty = $Status.Count -ne 0
        commit_sha = [string]$Commit[0]
    }
}

function Test-PilotExactCaseMatrix {
    param(
        [Parameter(Mandatory = $true)][int[]]$Actual,
        [Parameter(Mandatory = $true)][int[]]$Expected
    )

    return $Actual.Count -eq $Expected.Count -and
        @($Actual | Select-Object -Unique).Count -eq $Actual.Count -and
        (@($Actual | Sort-Object) -join ',') -ceq (@($Expected | Sort-Object) -join ',')
}

function Assert-PilotPreDispatchGate {
    param(
        [Parameter(Mandatory = $true)][ValidateSet('none', 'smoke', 'full')][string]$Gate,
        [Parameter(Mandatory = $true)][ValidateSet('baseline', 'orchestrated', 'all')][string]$Mode,
        [Parameter(Mandatory = $true)][int[]]$Cases,
        [Parameter(Mandatory = $true)][string]$CommitSha,
        [Parameter(Mandatory = $true)][string]$ProfileRoot,
        [Parameter(Mandatory = $true)][string]$PilotResultsRoot,
        [AllowNull()][object]$ResolvedPilotRoleProfile = $null,
        [AllowEmptyString()][string]$SmokeRunId = ''
    )

    if ($Gate -eq 'none') {
        return
    }
    $ExpectedCases = if ($Gate -eq 'smoke') { $script:PilotAcceptanceSmokeCases } else { $script:PilotAcceptanceFullCases }
    if ($Mode -cne 'all' -or -not (Test-PilotExactCaseMatrix -Actual $Cases -Expected $ExpectedCases)) {
        throw "$Gate gate requires Mode all and the exact documented case matrix."
    }
    if ($Gate -eq 'full') {
        $Errors = [System.Collections.Generic.List[string]]::new()
        if (-not (Test-PilotSmokeArtifact `
                -PilotResultsRoot $PilotResultsRoot `
                -SmokeRunId $SmokeRunId `
                -CommitSha $CommitSha `
                -ProfileRoot $ProfileRoot `
                -ResolvedPilotRoleProfile $ResolvedPilotRoleProfile `
                -Errors $Errors)) {
            throw ($Errors -join '; ')
        }
    }
}

function New-PilotFailureArtifactDirectory {
    param(
        [Parameter(Mandatory = $true)][ValidateNotNullOrEmpty()][string[]]$ArtifactRoots,
        [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')][string]$RunId
    )

    $Errors = [System.Collections.Generic.List[string]]::new()
    foreach ($ArtifactRoot in $ArtifactRoots) {
        for ($Attempt = 0; $Attempt -lt 8; $Attempt++) {
            $Suffix = if ($Attempt -eq 0) {
                ''
            }
            else {
                '-failure-' + ([guid]::NewGuid().ToString('N').Substring(0, 8))
            }
            $PrefixLength = 64 - $Suffix.Length
            $Identifier = $RunId.Substring(0, [Math]::Min($RunId.Length, $PrefixLength)) + $Suffix
            try {
                return New-PilotFreshDirectory -Root $ArtifactRoot -Identifier $Identifier
            }
            catch {
                $Errors.Add("${ArtifactRoot}: $($_.Exception.Message)")
            }
        }
    }
    throw "Unable to create a safe controller-owned failure artifact directory: $($Errors -join '; ')"
}

function Write-PilotFailureAcceptanceArtifact {
    param(
        [Parameter(Mandatory = $true)][ValidateNotNullOrEmpty()][string[]]$ArtifactRoots,
        [Parameter(Mandatory = $true)][string]$RunId,
        [Parameter(Mandatory = $true)][ValidateSet('none', 'smoke', 'full')][string]$Gate,
        [Parameter(Mandatory = $true)][ValidateSet('baseline', 'orchestrated', 'all')][string]$Mode,
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][int[]]$Cases,
        [Parameter(Mandatory = $true)][AllowEmptyString()][string]$CommitSha,
        [Parameter(Mandatory = $true)][bool]$SourceDirtyBefore,
        [Parameter(Mandatory = $true)][bool]$SourceDirtyAfter,
        [Parameter(Mandatory = $true)][string]$Reason,
        [ValidateSet('pre-dispatch', 'post-dispatch')][string]$Stage = 'pre-dispatch',
        [AllowEmptyCollection()][object[]]$Rows = @(),
        [AllowEmptyString()][string]$SummaryPath = '',
        [bool]$CloneSafetyOk = $false,
        [bool]$ManifestSafetyOk = $false,
        [Parameter(Mandatory = $true)][string]$ProfileRoot,
        [Parameter(Mandatory = $true)][string]$PilotResultsRoot,
        [AllowNull()][object]$ResolvedPilotRoleProfile = $null,
        [AllowEmptyString()][string]$SmokeRunId = ''
    )

    $ArtifactDirectory = New-PilotFailureArtifactDirectory -ArtifactRoots $ArtifactRoots -RunId $RunId
    $AcceptancePath = Join-Path $ArtifactDirectory 'acceptance.json'
    Assert-PilotSafeCandidateFile -Root $ArtifactDirectory -Path $AcceptancePath
    $Result = Invoke-PilotAcceptance `
        -Rows $Rows `
        -Gate $Gate `
        -Mode $Mode `
        -Cases $Cases `
        -Stage $Stage `
        -CommitSha $CommitSha `
        -SummaryPath $SummaryPath `
        -SourceDirtyBefore $SourceDirtyBefore `
        -SourceDirtyAfter $SourceDirtyAfter `
        -CloneSafetyOk $CloneSafetyOk `
        -ManifestSafetyOk $ManifestSafetyOk `
        -ProfileRoot $ProfileRoot `
        -PilotResultsRoot $PilotResultsRoot `
        -ResolvedPilotRoleProfile $ResolvedPilotRoleProfile `
        -SmokeRunId $SmokeRunId `
        -AdditionalErrors @($Reason)
    Write-PilotAcceptanceArtifact -Result $Result -Path $AcceptancePath
    return $AcceptancePath
}

function Test-PilotCloneSafetyEvidence {
    param(
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][string[]]$Workspaces,
        [Parameter(Mandatory = $true)][string]$CommitSha
    )

    if ($Workspaces.Count -eq 0) {
        return $false
    }
    foreach ($Workspace in $Workspaces) {
        if (-not (Test-PilotSafeExistingDirectory -Path $Workspace)) {
            return $false
        }
        $Head = @(& git -C $Workspace rev-parse --verify HEAD)
        if ($LASTEXITCODE -ne 0 -or $Head.Count -ne 1 -or $Head[0] -cne $CommitSha) {
            return $false
        }
    }
    return $true
}

function Test-PilotManifestSafetyEvidence {
    param([Parameter(Mandatory = $true)][AllowEmptyCollection()][string[]]$Workspaces)

    if ($Workspaces.Count -eq 0) {
        return $false
    }
    foreach ($Workspace in $Workspaces) {
        $Status = @(& git -C $Workspace status --porcelain -- .codex .agents)
        if ($LASTEXITCODE -ne 0 -or $Status.Count -ne 0) {
            return $false
        }
    }
    return $true
}
