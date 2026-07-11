$script:PilotMaxRolloutBytes = 8388608
$script:PilotMaxLineBytes = 1048576
$script:PilotMaxLineChars = 1048576
$script:PilotMaxRecords = 4096

function Test-PilotSafeIoPlatform {
    return [Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT
}

function Test-PilotReparseSafePath {
    param(
        [Parameter(Mandatory = $true)][string]$Root,
        [Parameter(Mandatory = $true)][string]$Path
    )
    if (-not (Test-PilotSafeIoPlatform)) {
        return $false
    }
    try {
        $RootPath = [System.IO.Path]::GetFullPath($Root).TrimEnd(
            [System.IO.Path]::DirectorySeparatorChar,
            [System.IO.Path]::AltDirectorySeparatorChar
        )
        $PathValue = [System.IO.Path]::GetFullPath($Path)
        $Prefix = $RootPath + [System.IO.Path]::DirectorySeparatorChar
        if (
            -not $PathValue.StartsWith($Prefix, [System.StringComparison]::OrdinalIgnoreCase) -or
            -not (Test-Path -LiteralPath $RootPath -PathType Container) -or
            -not (Test-Path -LiteralPath $PathValue -PathType Leaf)
        ) {
            return $false
        }
        $Current = $RootPath
        $Relative = $PathValue.Substring($Prefix.Length)
        $Parts = @($Relative -split '[\\/]')
        foreach ($Part in @('') + $Parts) {
            if (-not [string]::IsNullOrEmpty($Part)) {
                $Current = Join-Path $Current $Part
            }
            $Item = Get-Item -Force -LiteralPath $Current -ErrorAction Stop
            if (($Item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
                return $false
            }
        }
        return $true
    }
    catch {
        return $false
    }
}

function Open-PilotLockedFile {
    param([Parameter(Mandatory = $true)][string]$Path)
    return [System.IO.FileStream]::new(
        $Path,
        [System.IO.FileMode]::Open,
        [System.IO.FileAccess]::Read,
        [System.IO.FileShare]::None,
        4096,
        [System.IO.FileOptions]::SequentialScan
    )
}

function ConvertTo-PilotHex {
    param([Parameter(Mandatory = $true)][byte[]]$Bytes)
    return ([System.BitConverter]::ToString($Bytes)).Replace('-', '').ToLowerInvariant()
}

function Get-PilotLockedFileHash {
    param(
        [Parameter(Mandatory = $true)][string]$Root,
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][long]$MaxBytes
    )
    if (-not (Test-PilotReparseSafePath -Root $Root -Path $Path)) {
        return $null
    }
    $Stream = $null
    $Hash = $null
    try {
        $Stream = Open-PilotLockedFile -Path $Path
        if (
            -not (Test-PilotReparseSafePath -Root $Root -Path $Path) -or
            $Stream.Length -gt $MaxBytes
        ) {
            return $null
        }
        $Hash = [System.Security.Cryptography.SHA256]::Create()
        $Digest = $Hash.ComputeHash($Stream)
        if (-not (Test-PilotReparseSafePath -Root $Root -Path $Path)) {
            return $null
        }
        return [pscustomobject]@{
            resolved = [System.IO.Path]::GetFullPath($Path)
            size = [long]$Stream.Length
            sha256 = ConvertTo-PilotHex -Bytes $Digest
        }
    }
    catch {
        return $null
    }
    finally {
        if ($Hash) { $Hash.Dispose() }
        if ($Stream) { $Stream.Dispose() }
    }
}
