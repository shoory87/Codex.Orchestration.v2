function Test-PilotSafeExistingDirectory {
    param([Parameter(Mandatory = $true)][string]$Path)

    try {
        $Current = [System.IO.Path]::GetFullPath($Path)
        while ($true) {
            if (-not (Test-Path -LiteralPath $Current -PathType Container)) {
                return $false
            }
            $Item = Get-Item -Force -LiteralPath $Current -ErrorAction Stop
            if (($Item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
                return $false
            }
            $Parent = Split-Path -Parent $Current
            if ([string]::IsNullOrWhiteSpace($Parent) -or $Parent -ceq $Current) {
                return $true
            }
            $Current = $Parent
        }
    }
    catch {
        return $false
    }
}

function Resolve-PilotSafeDirectory {
    param([Parameter(Mandatory = $true)][string]$Path)

    $Candidate = [System.IO.Path]::GetFullPath($Path)
    $Missing = [System.Collections.Generic.List[string]]::new()
    while (-not (Test-Path -LiteralPath $Candidate)) {
        $Missing.Add($Candidate)
        $Parent = Split-Path -Parent $Candidate
        if ([string]::IsNullOrWhiteSpace($Parent) -or $Parent -ceq $Candidate) {
            throw "Unable to find a safe existing parent for pilot directory: $Path"
        }
        $Candidate = $Parent
    }
    if (-not (Test-PilotSafeExistingDirectory -Path $Candidate)) {
        throw "Pilot directory has an unsafe parent or reparse point: $Candidate"
    }
    for ($Index = $Missing.Count - 1; $Index -ge 0; $Index--) {
        New-Item -ItemType Directory -Path $Missing[$Index] -ErrorAction Stop | Out-Null
        if (-not (Test-PilotSafeExistingDirectory -Path $Missing[$Index])) {
            throw "Pilot directory became unsafe after creation: $($Missing[$Index])"
        }
    }
    return [System.IO.Path]::GetFullPath($Path)
}

function Test-PilotPathBelowRoot {
    param(
        [Parameter(Mandatory = $true)][string]$Root,
        [Parameter(Mandatory = $true)][string]$Path
    )

    $RootPath = [System.IO.Path]::GetFullPath($Root).TrimEnd(
        [System.IO.Path]::DirectorySeparatorChar,
        [System.IO.Path]::AltDirectorySeparatorChar
    )
    $PathValue = [System.IO.Path]::GetFullPath($Path)
    $Prefix = $RootPath + [System.IO.Path]::DirectorySeparatorChar
    return $PathValue.StartsWith($Prefix, [System.StringComparison]::OrdinalIgnoreCase)
}

function New-PilotFreshDirectory {
    param(
        [Parameter(Mandatory = $true)][string]$Root,
        [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')][string]$Identifier
    )

    $RootPath = Resolve-PilotSafeDirectory -Path $Root
    $Candidate = [System.IO.Path]::GetFullPath((Join-Path $RootPath $Identifier))
    if (-not (Test-PilotPathBelowRoot -Root $RootPath -Path $Candidate)) {
        throw "Unsafe pilot child directory: $Candidate"
    }
    if (Test-Path -LiteralPath $Candidate) {
        throw "Pilot directory must be fresh and must not be reused: $Candidate"
    }
    New-Item -ItemType Directory -Path $Candidate -ErrorAction Stop | Out-Null
    if (-not (Test-PilotSafeExistingDirectory -Path $Candidate)) {
        throw "Pilot directory is unsafe after creation: $Candidate"
    }
    return $Candidate
}

function Get-PilotFreshChildPath {
    param(
        [Parameter(Mandatory = $true)][string]$Root,
        [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')][string]$Identifier
    )

    $RootPath = Resolve-PilotSafeDirectory -Path $Root
    $Candidate = [System.IO.Path]::GetFullPath((Join-Path $RootPath $Identifier))
    if (-not (Test-PilotPathBelowRoot -Root $RootPath -Path $Candidate)) {
        throw "Unsafe pilot child path: $Candidate"
    }
    if (Test-Path -LiteralPath $Candidate) {
        throw "Pilot path must be fresh and must not be reused: $Candidate"
    }
    return $Candidate
}

function Test-PilotSafeCandidateFile {
    param(
        [Parameter(Mandatory = $true)][string]$Root,
        [Parameter(Mandatory = $true)][string]$Path
    )

    try {
        if (-not (Test-PilotPathBelowRoot -Root $Root -Path $Path)) {
            return $false
        }
        $Parent = Split-Path -Parent ([System.IO.Path]::GetFullPath($Path))
        if (-not (Test-PilotSafeExistingDirectory -Path $Parent)) {
            return $false
        }
        if (-not (Test-Path -LiteralPath $Path)) {
            return $true
        }
        $Item = Get-Item -Force -LiteralPath $Path -ErrorAction Stop
        return ($Item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -eq 0 -and
            -not $Item.PSIsContainer
    }
    catch {
        return $false
    }
}

function Assert-PilotSafeCandidateFile {
    param(
        [Parameter(Mandatory = $true)][string]$Root,
        [Parameter(Mandatory = $true)][string]$Path
    )

    if (-not (Test-PilotSafeCandidateFile -Root $Root -Path $Path)) {
        throw "Pilot artifact path is unsafe: $Path"
    }
}

function New-PilotEvaluationRunRoots {
    param(
        [Parameter(Mandatory = $true)][string]$ArtifactRoot,
        [Parameter(Mandatory = $true)][string]$WorkspaceRoot,
        [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')][string]$Identifier
    )

    $ArtifactBase = Resolve-PilotSafeDirectory -Path $ArtifactRoot
    $WorkspaceBase = Resolve-PilotSafeDirectory -Path $WorkspaceRoot
    if ($ArtifactBase -ceq $WorkspaceBase -or
        (Split-Path -Parent $ArtifactBase) -cne (Split-Path -Parent $WorkspaceBase)) {
        throw 'Pilot artifact and workspace roots must be distinct sibling directories.'
    }
    $Artifacts = New-PilotFreshDirectory -Root $ArtifactBase -Identifier $Identifier
    $Workspaces = New-PilotFreshDirectory -Root $WorkspaceBase -Identifier $Identifier
    return [pscustomobject]@{
        artifacts = $Artifacts
        workspaces = $Workspaces
    }
}
