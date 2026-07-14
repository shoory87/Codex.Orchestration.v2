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
        $RootAncestor = $RootPath
        while ($true) {
            $AncestorItem = Get-Item -Force -LiteralPath $RootAncestor -ErrorAction Stop
            if (($AncestorItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
                return $false
            }
            $Parent = Split-Path -Parent $RootAncestor
            if ([string]::IsNullOrWhiteSpace($Parent) -or $Parent -ceq $RootAncestor) {
                break
            }
            $RootAncestor = $Parent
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
        # Permit simultaneous verified readers while refusing new writers or deleters.
        [System.IO.FileShare]::Read,
        4096,
        [System.IO.FileOptions]::SequentialScan
    )
}

function Get-PilotLockedUtf8Text {
    param(
        [Parameter(Mandatory = $true)][string]$Root,
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][long]$MaxBytes
    )

    if (-not (Test-PilotReparseSafePath -Root $Root -Path $Path)) {
        return $null
    }
    $Stream = $null
    try {
        $Stream = Open-PilotLockedFile -Path $Path
        if ($Stream.Length -gt $MaxBytes -or -not (Test-PilotReparseSafePath -Root $Root -Path $Path)) {
            return $null
        }
        $Bytes = [byte[]]::new([int]$Stream.Length)
        $Offset = 0
        while ($Offset -lt $Bytes.Length) {
            $Read = $Stream.Read($Bytes, $Offset, $Bytes.Length - $Offset)
            if ($Read -le 0) {
                return $null
            }
            $Offset += $Read
        }
        if (-not (Test-PilotReparseSafePath -Root $Root -Path $Path)) {
            return $null
        }
        $Text = [System.Text.UTF8Encoding]::new($false, $true).GetString($Bytes)
        if ($Text.StartsWith([string][char]0xFEFF, [System.StringComparison]::Ordinal)) {
            return $Text.Substring(1)
        }
        return $Text
    }
    catch {
        return $null
    }
    finally {
        if ($null -ne $Stream) { $Stream.Dispose() }
    }
}

function Get-PilotLockedUtf8Snapshot {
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
        $Size = [long]$Stream.Length
        if ($Size -gt $MaxBytes -or -not (Test-PilotReparseSafePath -Root $Root -Path $Path)) {
            return $null
        }
        $Bytes = [byte[]]::new([int]$Size)
        $Offset = 0
        while ($Offset -lt $Bytes.Length) {
            $Read = $Stream.Read($Bytes, $Offset, $Bytes.Length - $Offset)
            if ($Read -le 0) {
                return $null
            }
            $Offset += $Read
        }
        if ($Stream.Length -ne $Size -or -not (Test-PilotReparseSafePath -Root $Root -Path $Path)) {
            return $null
        }
        $Hash = [System.Security.Cryptography.SHA256]::Create()
        $Text = [System.Text.UTF8Encoding]::new($false, $true).GetString($Bytes)
        if ($Text.StartsWith([string][char]0xFEFF, [System.StringComparison]::Ordinal)) {
            $Text = $Text.Substring(1)
        }
        return [pscustomobject]@{
            resolved = [System.IO.Path]::GetFullPath($Path)
            size = $Size
            sha256 = ConvertTo-PilotHex -Bytes $Hash.ComputeHash($Bytes)
            text = $Text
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

function Open-PilotReadLease {
    param(
        [Parameter(Mandatory = $true)][string]$Root,
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][long]$MaxBytes
    )
    if (-not (Test-PilotReparseSafePath -Root $Root -Path $Path)) {
        return $null
    }
    $Stream = $null
    try {
        $Stream = [System.IO.FileStream]::new(
            $Path,
            [System.IO.FileMode]::Open,
            [System.IO.FileAccess]::Read,
            [System.IO.FileShare]::Read,
            4096,
            [System.IO.FileOptions]::SequentialScan
        )
        if (
            -not (Test-PilotReparseSafePath -Root $Root -Path $Path) -or
            $Stream.Length -gt $MaxBytes
        ) {
            $Stream.Dispose()
            return $null
        }
        return [pscustomobject]@{
            resolved = [System.IO.Path]::GetFullPath($Path)
            stream = $Stream
        }
    }
    catch {
        if ($Stream) { $Stream.Dispose() }
        return $null
    }
}

function Open-PilotSnapshotLeases {
    param(
        [Parameter(Mandatory = $true)][string]$Root,
        [Parameter(Mandatory = $true)][string[]]$RelativePaths,
        [Parameter(Mandatory = $true)][long]$MaxBytes
    )
    $Leases = [System.Collections.Generic.List[object]]::new()
    foreach ($Relative in $RelativePaths) {
        $Path = [System.IO.Path]::GetFullPath((Join-Path $Root $Relative))
        $Lease = Open-PilotReadLease -Root $Root -Path $Path -MaxBytes $MaxBytes
        if ($null -eq $Lease) {
            foreach ($Opened in $Leases) { $Opened.stream.Dispose() }
            return @()
        }
        $Leases.Add($Lease)
    }
    return @($Leases)
}

function Get-PilotLeaseHash {
    param(
        [Parameter(Mandatory = $true)][string]$Root,
        [Parameter(Mandatory = $true)][pscustomobject]$Lease
    )
    if (-not (Test-PilotReparseSafePath -Root $Root -Path ([string]$Lease.resolved))) {
        return $null
    }
    $Hash = [System.Security.Cryptography.SHA256]::Create()
    try {
        $Lease.stream.Position = 0
        $Digest = $Hash.ComputeHash($Lease.stream)
        if (-not (Test-PilotReparseSafePath -Root $Root -Path ([string]$Lease.resolved))) {
            return $null
        }
        return [pscustomobject]@{
            resolved = [string]$Lease.resolved
            size = [long]$Lease.stream.Length
            sha256 = ConvertTo-PilotHex -Bytes $Digest
        }
    }
    finally {
        $Hash.Dispose()
    }
}

function Close-PilotSnapshotLeases {
    param([Parameter(Mandatory = $true)][AllowEmptyCollection()][object[]]$Leases)
    foreach ($Lease in $Leases) {
        if ($Lease -and $Lease.stream) { $Lease.stream.Dispose() }
    }
}
