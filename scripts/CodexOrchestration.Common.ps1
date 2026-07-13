$script:CodexRoleNames = @('deep-reasoner', 'worker', 'runner', 'reviewer')
$script:CodexRoleSandboxPolicy = @{
    'deep-reasoner' = 'read-only'
    'worker' = 'workspace-write'
    'runner' = 'read-only'
    'reviewer' = 'read-only'
}
$script:CodexMaxPersistedRolloutBytes = 8388608
$script:CodexMaxPersistedRolloutLineBytes = 1048576
$script:CodexMaxPersistedRolloutLineChars = 1048576
$script:CodexMaxPersistedRolloutRecords = 4096

function Get-CodexExpectedSandbox {
    param([Parameter(Mandatory = $true)][string]$Role)

    if (-not $script:CodexRoleSandboxPolicy.ContainsKey($Role)) {
        throw "Unknown Codex orchestration role '$Role'."
    }
    return [string]$script:CodexRoleSandboxPolicy[$Role]
}

function Test-CodexPathTraversal {
    param([Parameter(Mandatory = $true)][string]$Path)

    return @($Path -split '[\\/]' | Where-Object { $_ -eq '..' }).Count -gt 0
}

function Test-CodexPathEntryExists {
    param([Parameter(Mandatory = $true)][string]$Path)

    $FullPath = [System.IO.Path]::GetFullPath($Path)
    if (Test-Path -LiteralPath $FullPath) {
        return $true
    }
    try {
        [System.IO.File]::GetAttributes($FullPath) | Out-Null
        return $true
    }
    catch [System.IO.FileNotFoundException] {
        return $false
    }
    catch [System.IO.DirectoryNotFoundException] {
        return $false
    }
    catch {
        throw "Cannot safely inspect path '$FullPath': $($_.Exception.Message)"
    }
}

function Assert-CodexNoReparseAncestor {
    param([Parameter(Mandatory = $true)][string]$Path)

    $Current = [System.IO.FileInfo]::new([System.IO.Path]::GetFullPath($Path))
    while ($null -ne $Current) {
        try {
            $Attributes = [System.IO.File]::GetAttributes($Current.FullName)
        }
        catch {
            throw "Cannot safely inspect path '$($Current.FullName)': $($_.Exception.Message)"
        }
        if (($Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "Reparse-point path is not allowed: $($Current.FullName)"
        }
        $Current = $Current.Directory
    }
}

function Assert-CodexSafeExistingDirectory {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$Label
    )

    if (-not (Test-Path -LiteralPath $Path -PathType Container)) {
        throw "$Label directory is missing: $Path"
    }
    Assert-CodexNoReparseAncestor -Path $Path
    return (Resolve-Path -LiteralPath $Path -ErrorAction Stop).Path
}

function Assert-CodexSafeRegularFile {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$Label
    )

    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "$Label file is missing: $Path"
    }
    Assert-CodexNoReparseAncestor -Path $Path
    $Item = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
    if ($Item.PSIsContainer) {
        throw "$Label must be a regular file: $Path"
    }
    return [System.IO.Path]::GetFullPath($Path)
}

function Test-CodexPathIsWithin {
    param(
        [Parameter(Mandatory = $true)][string]$Root,
        [Parameter(Mandatory = $true)][string]$Candidate
    )

    $RootPath = [System.IO.Path]::GetFullPath($Root).TrimEnd(
        [System.IO.Path]::DirectorySeparatorChar,
        [System.IO.Path]::AltDirectorySeparatorChar
    )
    $CandidatePath = [System.IO.Path]::GetFullPath($Candidate)
    return (
        $CandidatePath.Equals($RootPath, [System.StringComparison]::OrdinalIgnoreCase) -or
        $CandidatePath.StartsWith(
            $RootPath + [System.IO.Path]::DirectorySeparatorChar,
            [System.StringComparison]::OrdinalIgnoreCase
        )
    )
}

function Get-CodexPhysicalExistingPath {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$Label
    )

    $SafePath = Assert-CodexSafeExistingDirectory -Path $Path -Label $Label
    if ($env:OS -ne 'Windows_NT') {
        throw "$Label physical-path validation requires Windows."
    }
    if ($null -eq ('CodexOrchestrationNativePath' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32.SafeHandles;

public static class CodexOrchestrationNativePath
{
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern SafeFileHandle CreateFile(
        string fileName,
        uint desiredAccess,
        FileShare shareMode,
        IntPtr securityAttributes,
        FileMode creationDisposition,
        uint flagsAndAttributes,
        IntPtr templateFile);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern uint GetFinalPathNameByHandle(
        SafeFileHandle file,
        StringBuilder path,
        uint length,
        uint flags);

    public static string Resolve(string path)
    {
        const uint FileReadAttributes = 0x80;
        const uint FileFlagBackupSemantics = 0x02000000;
        using (SafeFileHandle handle = CreateFile(
            path,
            FileReadAttributes,
            FileShare.Read | FileShare.Write | FileShare.Delete,
            IntPtr.Zero,
            FileMode.Open,
            FileFlagBackupSemantics,
            IntPtr.Zero))
        {
            if (handle.IsInvalid)
            {
                throw new Win32Exception(Marshal.GetLastWin32Error());
            }
            uint required = GetFinalPathNameByHandle(handle, null, 0, 0);
            if (required == 0)
            {
                throw new Win32Exception(Marshal.GetLastWin32Error());
            }
            StringBuilder buffer = new StringBuilder((int)required + 1);
            uint copied = GetFinalPathNameByHandle(handle, buffer, (uint)buffer.Capacity, 0);
            if (copied == 0 || copied >= buffer.Capacity)
            {
                throw new Win32Exception(Marshal.GetLastWin32Error());
            }
            string finalPath = buffer.ToString();
            if (finalPath.StartsWith(@"\\?\UNC\", StringComparison.OrdinalIgnoreCase))
            {
                return @"\\" + finalPath.Substring(8);
            }
            if (finalPath.StartsWith(@"\\?\", StringComparison.OrdinalIgnoreCase))
            {
                return finalPath.Substring(4);
            }
            return finalPath;
        }
    }
}

'@
    }
    try {
        return [CodexOrchestrationNativePath]::Resolve($SafePath)
    }
    catch {
        throw "Cannot resolve physical $Label path '$SafePath': $($_.Exception.Message)"
    }
}

function Get-CodexPhysicalRegularFilePath {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$Label
    )

    $SafePath = Assert-CodexSafeRegularFile -Path $Path -Label $Label
    $Parent = [System.IO.Path]::GetDirectoryName($SafePath)
    if ([string]::IsNullOrWhiteSpace($Parent)) {
        throw "$Label has no safe parent directory: $SafePath"
    }
    $PhysicalParent = Get-CodexPhysicalExistingPath -Path $Parent -Label "$Label parent"
    return Join-Path $PhysicalParent ([System.IO.Path]::GetFileName($SafePath))
}

function Resolve-CodexTrustedExecutable {
    param(
        [Parameter(Mandatory = $true)][string]$Workspace,
        [string]$ControllerDirectory = (Get-Location).Path
    )

    $WorkspacePhysicalPath = Get-CodexPhysicalExistingPath -Path $Workspace -Label 'Workspace'
    $ControllerPhysicalPath = Get-CodexPhysicalExistingPath -Path $ControllerDirectory -Label 'Controller current directory'
    $Candidates = @(Get-Command -Name 'codex' -CommandType Application -All -ErrorAction SilentlyContinue)
    $Rejected = [System.Collections.Generic.List[string]]::new()

    foreach ($Candidate in $Candidates) {
        $CandidatePath = [string]$Candidate.Path
        if ([string]::IsNullOrWhiteSpace($CandidatePath)) {
            continue
        }
        try {
            $PhysicalPath = Get-CodexPhysicalRegularFilePath -Path $CandidatePath -Label 'Codex executable'
            if (Test-CodexPathIsWithin -Root $WorkspacePhysicalPath -Candidate $PhysicalPath) {
                $Rejected.Add("$CandidatePath is within the workspace")
                continue
            }
            if (Test-CodexPathIsWithin -Root $ControllerPhysicalPath -Candidate $PhysicalPath) {
                $Rejected.Add("$CandidatePath is within the controller current directory")
                continue
            }
            return $PhysicalPath
        }
        catch {
            $Rejected.Add("${CandidatePath}: $($_.Exception.Message)")
        }
    }

    $Detail = if ($Rejected.Count -gt 0) { " Rejected candidates: $($Rejected -join '; ')" } else { '' }
    throw "No trusted Codex executable is available outside the workspace and controller current directory.$Detail"
}

function Get-CodexPhysicalCandidatePath {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$Label
    )

    $Current = [System.IO.Path]::GetFullPath($Path)
    $MissingSegments = [System.Collections.Generic.List[string]]::new()
    while (-not (Test-CodexPathEntryExists -Path $Current)) {
        $Name = [System.IO.Path]::GetFileName($Current)
        $Parent = [System.IO.Path]::GetDirectoryName($Current)
        if ([string]::IsNullOrWhiteSpace($Name) -or [string]::IsNullOrWhiteSpace($Parent)) {
            throw "$Label path has no safe existing ancestor: $Path"
        }
        $MissingSegments.Insert(0, $Name)
        $Current = $Parent
    }
    $PhysicalPath = Get-CodexPhysicalExistingPath -Path $Current -Label "$Label ancestor"
    foreach ($Segment in $MissingSegments) {
        $PhysicalPath = Join-Path $PhysicalPath $Segment
    }
    return $PhysicalPath
}

function Assert-CodexExternalPhysicalPath {
    param(
        [Parameter(Mandatory = $true)][string]$WorkspacePhysicalPath,
        [Parameter(Mandatory = $true)][string]$CandidatePhysicalPath,
        [Parameter(Mandatory = $true)][string]$Label
    )

    if (Test-CodexPathIsWithin -Root $WorkspacePhysicalPath -Candidate $CandidatePhysicalPath) {
        throw "$Label must be external to the workspace: $CandidatePhysicalPath"
    }
    if (Test-CodexPathIsWithin -Root $CandidatePhysicalPath -Candidate $WorkspacePhysicalPath) {
        throw "$Label must not contain the workspace: $CandidatePhysicalPath"
    }
}

function Assert-CodexExternalSessionRoot {
    param(
        [Parameter(Mandatory = $true)][string]$Workspace,
        [Parameter(Mandatory = $true)][string]$SessionRoot
    )

    $WorkspacePhysicalPath = Get-CodexPhysicalExistingPath -Path $Workspace -Label 'Workspace'
    $SessionPhysicalPath = Get-CodexPhysicalCandidatePath -Path $SessionRoot -Label 'Codex session root'
    Assert-CodexExternalPhysicalPath `
        -WorkspacePhysicalPath $WorkspacePhysicalPath `
        -CandidatePhysicalPath $SessionPhysicalPath `
        -Label 'Codex session root'
    if (Test-CodexPathEntryExists -Path $SessionRoot) {
        $SafeSessionRoot = Assert-CodexSafeExistingDirectory -Path $SessionRoot -Label 'Codex session root'
        $ExistingPhysicalPath = Get-CodexPhysicalExistingPath -Path $SafeSessionRoot -Label 'Codex session root'
        Assert-CodexExternalPhysicalPath `
            -WorkspacePhysicalPath $WorkspacePhysicalPath `
            -CandidatePhysicalPath $ExistingPhysicalPath `
            -Label 'Codex session root'
        return $SafeSessionRoot
    }
    return [System.IO.Path]::GetFullPath($SessionRoot)
}

function New-CodexControllerArtifactDirectory {
    param(
        [Parameter(Mandatory = $true)][string]$Workspace,
        [Parameter(Mandatory = $true)][string]$OutputDirectory
    )

    if (Test-CodexPathTraversal -Path $OutputDirectory) {
        throw "Output directory path must not contain parent traversal: $OutputDirectory"
    }
    $WorkspacePath = Assert-CodexSafeExistingDirectory -Path $Workspace -Label 'Workspace'
    $WorkspacePhysicalPath = Get-CodexPhysicalExistingPath -Path $WorkspacePath -Label 'Workspace'
    $Candidate = [System.IO.Path]::GetFullPath($OutputDirectory)
    if (Test-CodexPathEntryExists -Path $Candidate) {
        throw "Controller artifact directory must be fresh and must not already exist: $Candidate"
    }
    $Parent = [System.IO.Path]::GetDirectoryName($Candidate)
    if ([string]::IsNullOrWhiteSpace($Parent)) {
        throw "Controller artifact directory has no safe parent: $Candidate"
    }
    $ParentPath = Assert-CodexSafeExistingDirectory -Path $Parent -Label 'Controller artifact parent'
    $OutputPath = Join-Path $ParentPath ([System.IO.Path]::GetFileName($Candidate))
    $ParentPhysicalPath = Get-CodexPhysicalExistingPath -Path $ParentPath -Label 'Controller artifact parent'
    $CandidatePhysicalPath = Join-Path $ParentPhysicalPath ([System.IO.Path]::GetFileName($Candidate))
    Assert-CodexExternalPhysicalPath `
        -WorkspacePhysicalPath $WorkspacePhysicalPath `
        -CandidatePhysicalPath $CandidatePhysicalPath `
        -Label 'Controller artifact directory'
    New-Item -ItemType Directory -Path $OutputPath -ErrorAction Stop | Out-Null
    $CreatedPath = Assert-CodexSafeExistingDirectory -Path $OutputPath -Label 'Controller artifact'
    $CreatedPhysicalPath = Get-CodexPhysicalExistingPath -Path $CreatedPath -Label 'Controller artifact'
    Assert-CodexExternalPhysicalPath `
        -WorkspacePhysicalPath $WorkspacePhysicalPath `
        -CandidatePhysicalPath $CreatedPhysicalPath `
        -Label 'Controller artifact directory'
    return $CreatedPath
}

function Get-CodexFreshArtifactFilePath {
    param(
        [Parameter(Mandatory = $true)][string]$ArtifactRoot,
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][string]$Label
    )

    $RootPath = Assert-CodexSafeExistingDirectory -Path $ArtifactRoot -Label 'Controller artifact'
    $Path = Get-CodexContainedPath -Root $RootPath -Child (Join-Path $RootPath $Name) -Label $Label
    if (Test-CodexPathEntryExists -Path $Path) {
        throw "$Label artifact must be fresh and must not already exist: $Path"
    }
    return $Path
}

function New-CodexControllerArtifactFile {
    param(
        [Parameter(Mandatory = $true)][string]$ArtifactRoot,
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][string]$Label
    )

    $Path = Get-CodexFreshArtifactFilePath -ArtifactRoot $ArtifactRoot -Name $Name -Label $Label
    $Stream = [System.IO.File]::Open(
        $Path,
        [System.IO.FileMode]::CreateNew,
        [System.IO.FileAccess]::Write,
        [System.IO.FileShare]::None
    )
    $Stream.Dispose()
    return Assert-CodexSafeRegularFile -Path $Path -Label $Label
}

function Get-CodexContainedPath {
    param(
        [Parameter(Mandatory = $true)][string]$Root,
        [Parameter(Mandatory = $true)][string]$Child,
        [Parameter(Mandatory = $true)][string]$Label
    )

    $RootPath = [System.IO.Path]::GetFullPath($Root).TrimEnd(
        [System.IO.Path]::DirectorySeparatorChar,
        [System.IO.Path]::AltDirectorySeparatorChar
    )
    $ChildPath = [System.IO.Path]::GetFullPath($Child)
    $Prefix = $RootPath + [System.IO.Path]::DirectorySeparatorChar
    if (-not $ChildPath.StartsWith($Prefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "$Label path escapes its allowed root: $ChildPath"
    }
    return $ChildPath
}

function Get-CodexRoleContract {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$Workspace,
        [Parameter(Mandatory = $true)][string]$Role
    )

    $ExpectedSandbox = Get-CodexExpectedSandbox -Role $Role
    if (Test-CodexPathTraversal -Path $Workspace) {
        throw "Workspace path must not contain parent traversal: $Workspace"
    }
    $WorkspacePath = Assert-CodexSafeExistingDirectory -Path $Workspace -Label 'Workspace'
    $ContractCandidate = Join-Path $WorkspacePath ".codex\agents\$Role.toml"
    $ContractPath = Get-CodexContainedPath -Root $WorkspacePath -Child $ContractCandidate -Label 'Role contract'
    if (-not (Test-CodexPathEntryExists -Path $ContractPath)) {
        throw "Role contract is missing: $ContractPath"
    }
    $ContractPath = Assert-CodexSafeRegularFile -Path $ContractPath -Label 'Role contract'

    $Text = Get-Content -Raw -Encoding UTF8 -LiteralPath $ContractPath
    $Values = @{}
    $InstructionMatches = [regex]::Matches(
        $Text,
        '(?ms)^\s*developer_instructions\s*=\s*"""(.*?)"""\s*$'
    )
    if ($InstructionMatches.Count -ne 1) {
        throw "Role '$Role' must define developer_instructions exactly once as a triple-quoted string."
    }
    $DeveloperInstructions = $InstructionMatches[0].Groups[1].Value.Trim()
    if ([string]::IsNullOrWhiteSpace($DeveloperInstructions)) {
        throw "Role '$Role' developer_instructions must not be empty."
    }
    $TextWithoutInstructions = [regex]::Replace(
        $Text,
        '(?ms)^\s*developer_instructions\s*=\s*""".*?"""\s*$',
        ''
    )
    foreach ($Line in ($TextWithoutInstructions -split "`r?`n")) {
        $Trimmed = $Line.Trim()
        if ([string]::IsNullOrWhiteSpace($Trimmed) -or $Trimmed.StartsWith('#')) {
            continue
        }
        if ($Trimmed -notmatch '^(name|description|model|model_reasoning_effort|sandbox_mode)\s*=\s*"([^"]*)"\s*(?:#.*)?$') {
            throw "Role '$Role' contains malformed or unsupported TOML: $Trimmed"
        }
        $Key = [string]$Matches[1]
        $Value = [string]$Matches[2]
        if ($Values.ContainsKey($Key)) {
            throw "Role '$Role' contains duplicate $Key values."
        }
        $Values[$Key] = $Value
    }
    foreach ($Key in @('name', 'description', 'model', 'model_reasoning_effort', 'sandbox_mode')) {
        if (-not $Values.ContainsKey($Key) -or [string]::IsNullOrWhiteSpace([string]$Values[$Key])) {
            throw "Role '$Role' is missing required $Key."
        }
    }
    if ([string]$Values.sandbox_mode -cne $ExpectedSandbox) {
        throw "Role '$Role' sandbox_mode violates fixed controller policy; expected '$ExpectedSandbox'."
    }

    return [pscustomobject]@{
        role = $Role
        model = [string]$Values.model
        reasoning_effort = [string]$Values.model_reasoning_effort
        sandbox = $ExpectedSandbox
        developer_instructions = $DeveloperInstructions
    }
}

function Resolve-CodexRoleContract {
    param(
        [Parameter(Mandatory = $true)][string]$Workspace,
        [Parameter(Mandatory = $true)][string]$Role,
        [AllowNull()][pscustomobject]$Snapshot = $null
    )

    if ($null -eq $Snapshot) {
        return Get-CodexRoleContract -Workspace $Workspace -Role $Role
    }
    if ([string]$Snapshot.role -cne $Role) {
        throw "Role contract snapshot does not match requested role '$Role'."
    }
    foreach ($Name in @('model', 'reasoning_effort', 'sandbox', 'developer_instructions')) {
        if ($null -eq $Snapshot.PSObject.Properties[$Name]) {
            throw "Role contract snapshot for '$Role' is missing $Name."
        }
        if ([string]::IsNullOrWhiteSpace([string]$Snapshot.$Name)) {
            throw "Role contract snapshot for '$Role' contains an empty $Name."
        }
    }
    $ExpectedSandbox = Get-CodexExpectedSandbox -Role $Role
    if ([string]$Snapshot.sandbox -cne $ExpectedSandbox) {
        throw "Role contract snapshot for '$Role' violates fixed controller sandbox policy."
    }
    return [pscustomobject]@{
        role = [string]$Snapshot.role
        model = [string]$Snapshot.model
        reasoning_effort = [string]$Snapshot.reasoning_effort
        sandbox = $ExpectedSandbox
        developer_instructions = [string]$Snapshot.developer_instructions
    }
}

function Get-CodexSessionFiles {
    param(
        [Parameter(Mandatory = $true)][string]$Workspace,
        [Parameter(Mandatory = $true)][string]$SessionRoot
    )

    $SafeSessionCandidate = Assert-CodexExternalSessionRoot -Workspace $Workspace -SessionRoot $SessionRoot
    if (-not (Test-CodexPathEntryExists -Path $SessionRoot)) {
        return @()
    }
    $SafeSessionRoot = Assert-CodexSafeExistingDirectory -Path $SafeSessionCandidate -Label 'Codex session root'
    $Directories = [System.Collections.Generic.Queue[string]]::new()
    $Directories.Enqueue($SafeSessionRoot)
    $Files = [System.Collections.Generic.List[string]]::new()
    while ($Directories.Count -gt 0) {
        $Directory = $Directories.Dequeue()
        foreach ($Item in Get-ChildItem -LiteralPath $Directory -Force -ErrorAction Stop) {
            $FullName = [string]$Item.FullName
            Assert-CodexNoReparseAncestor -Path $FullName
            if ($Item.PSIsContainer) {
                $Directories.Enqueue((Assert-CodexSafeExistingDirectory -Path $FullName -Label 'Codex session directory'))
            }
            elseif ($Item.Extension -eq '.jsonl') {
                $Files.Add((Assert-CodexSafeRegularFile -Path $FullName -Label 'Codex session evidence'))
            }
        }
    }
    return @($Files | Sort-Object)
}

function Add-CodexDiagnostic {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$Message
    )

    $SafePath = Assert-CodexSafeRegularFile -Path $Path -Label 'Diagnostics'
    Add-Content -Encoding UTF8 -LiteralPath $SafePath -Value $Message
}

function Test-CodexEventStream {
    param(
        [Parameter(Mandatory = $true)][string]$EventsPath,
        [Parameter(Mandatory = $true)][string]$DiagnosticsPath
    )

    $Valid = $true
    $EventCount = 0
    $LineNumber = 0
    $ThreadStartedCount = 0
    $TurnCompletedCount = 0
    $ThreadId = ''
    $ThreadStartedIndex = -1
    $TurnCompletedIndex = -1
    $LastEventType = ''
    $TerminalThreadIdPresent = $false
    $TerminalThreadIds = [System.Collections.Generic.List[string]]::new()
    $SafeEventsPath = Assert-CodexSafeRegularFile -Path $EventsPath -Label 'Events'

    foreach ($Line in Get-Content -Encoding UTF8 -LiteralPath $SafeEventsPath) {
        $LineNumber++
        if ([string]::IsNullOrWhiteSpace($Line)) {
            continue
        }
        $EventCount++
        try {
            $Event = $Line | ConvertFrom-Json -ErrorAction Stop
        }
        catch {
            $Valid = $false
            Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Invalid JSON stdout line $LineNumber."
            continue
        }

        $EventType = [string]$Event.type
        $LastEventType = $EventType
        if ($EventType -eq 'thread.started') {
            $ThreadStartedCount++
            if ($ThreadStartedIndex -lt 0) {
                $ThreadStartedIndex = $EventCount
            }
            $ThreadIdProperty = $Event.PSObject.Properties['thread_id']
            if (
                $null -eq $ThreadIdProperty -or
                $ThreadIdProperty.Value -isnot [string] -or
                [string]::IsNullOrWhiteSpace($ThreadIdProperty.Value)
            ) {
                $Valid = $false
                Add-CodexDiagnostic -Path $DiagnosticsPath -Message 'Codex emitted a thread.started event without a thread ID.'
            }
            elseif ($ThreadStartedCount -eq 1) {
                $ThreadId = $ThreadIdProperty.Value
            }
        }
        elseif ($EventType -eq 'turn.completed') {
            $TurnCompletedCount++
            if ($TurnCompletedIndex -lt 0) {
                $TurnCompletedIndex = $EventCount
            }
            $ThreadIdProperty = $Event.PSObject.Properties['thread_id']
            if ($null -ne $ThreadIdProperty) {
                $TerminalThreadIdPresent = $true
                if (
                    $ThreadIdProperty.Value -isnot [string] -or
                    [string]::IsNullOrWhiteSpace($ThreadIdProperty.Value)
                ) {
                    $Valid = $false
                    Add-CodexDiagnostic -Path $DiagnosticsPath -Message 'Codex turn.completed thread ID must be a nonblank string when present.'
                }
                else {
                    $TerminalThreadIds.Add($ThreadIdProperty.Value)
                }
            }
        }
    }

    if ($EventCount -eq 0) {
        $Valid = $false
        Add-CodexDiagnostic -Path $DiagnosticsPath -Message 'Codex emitted no nonblank JSON events.'
    }
    if ($ThreadStartedCount -ne 1) {
        $Valid = $false
        Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Codex must emit exactly one thread.started event; observed $ThreadStartedCount."
    }
    if ([string]::IsNullOrWhiteSpace($ThreadId)) {
        $Valid = $false
        Add-CodexDiagnostic -Path $DiagnosticsPath -Message 'Codex did not emit a thread.started ID.'
    }
    if ($TurnCompletedCount -ne 1) {
        $Valid = $false
        Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Codex must emit exactly one terminal turn.completed event; observed $TurnCompletedCount."
    }
    elseif ($TurnCompletedIndex -le $ThreadStartedIndex -or $LastEventType -ne 'turn.completed') {
        $Valid = $false
        Add-CodexDiagnostic -Path $DiagnosticsPath -Message 'Codex terminal turn.completed event is not the final event after thread.started.'
    }
    elseif ($TerminalThreadIdPresent -and (
        $TerminalThreadIds.Count -ne 1 -or
        [string]::IsNullOrWhiteSpace($TerminalThreadIds[0])
    )) {
        $Valid = $false
        Add-CodexDiagnostic -Path $DiagnosticsPath -Message 'Codex turn.completed event must include exactly one nonblank thread ID when present.'
    }
    elseif ($TerminalThreadIdPresent -and $TerminalThreadIds[0] -ne $ThreadId) {
        $Valid = $false
        Add-CodexDiagnostic -Path $DiagnosticsPath -Message 'Codex turn.completed thread ID does not match thread.started.'
    }

    return [pscustomobject]@{
        valid = $Valid
        thread_id = $ThreadId
    }
}

function Test-CodexSafeSessionEvidencePath {
    param(
        [Parameter(Mandatory = $true)][string]$SessionRoot,
        [Parameter(Mandatory = $true)][string]$Path
    )

    try {
        $SafeRoot = Assert-CodexSafeExistingDirectory -Path $SessionRoot -Label 'Codex session root'
        $Candidate = [System.IO.Path]::GetFullPath($Path)
        if (
            -not (Test-CodexPathIsWithin -Root $SafeRoot -Candidate $Candidate) -or
            -not (Test-Path -LiteralPath $Candidate -PathType Leaf)
        ) {
            return $false
        }
        Assert-CodexSafeRegularFile -Path $Candidate -Label 'Persisted rollout' | Out-Null
        return $true
    }
    catch {
        return $false
    }
}

function Open-CodexLockedFile {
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

function Get-CodexLockedFileIdentity {
    param([Parameter(Mandatory = $true)][System.IO.FileStream]$Stream)

    if ($env:OS -ne 'Windows_NT') {
        throw 'Persisted rollout file identity validation requires Windows.'
    }
    if ($null -eq ('CodexOrchestrationNativeFileIdentity' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32.SafeHandles;

[StructLayout(LayoutKind.Sequential)]
public struct CodexOrchestrationByHandleFileInformation
{
    public uint FileAttributes;
    public System.Runtime.InteropServices.ComTypes.FILETIME CreationTime;
    public System.Runtime.InteropServices.ComTypes.FILETIME LastAccessTime;
    public System.Runtime.InteropServices.ComTypes.FILETIME LastWriteTime;
    public uint VolumeSerialNumber;
    public uint FileSizeHigh;
    public uint FileSizeLow;
    public uint NumberOfLinks;
    public uint FileIndexHigh;
    public uint FileIndexLow;
}

public static class CodexOrchestrationNativeFileIdentity
{
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetFileInformationByHandle(
        SafeFileHandle file,
        out CodexOrchestrationByHandleFileInformation information);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern uint GetFinalPathNameByHandle(
        SafeFileHandle file,
        StringBuilder path,
        uint length,
        uint flags);

    private static string GetFinalPath(SafeFileHandle file)
    {
        uint required = GetFinalPathNameByHandle(file, null, 0, 0);
        if (required == 0)
        {
            throw new Win32Exception(Marshal.GetLastWin32Error());
        }
        StringBuilder buffer = new StringBuilder((int)required + 1);
        uint copied = GetFinalPathNameByHandle(file, buffer, (uint)buffer.Capacity, 0);
        if (copied == 0 || copied >= buffer.Capacity)
        {
            throw new Win32Exception(Marshal.GetLastWin32Error());
        }
        string finalPath = buffer.ToString();
        if (finalPath.StartsWith(@"\\?\UNC\", StringComparison.OrdinalIgnoreCase))
        {
            return @"\\" + finalPath.Substring(8);
        }
        if (finalPath.StartsWith(@"\\?\", StringComparison.OrdinalIgnoreCase))
        {
            return finalPath.Substring(4);
        }
        return finalPath;
    }

    public static string Describe(SafeFileHandle file)
    {
        if (file == null || file.IsInvalid || file.IsClosed)
        {
            throw new ArgumentException("File handle is invalid.");
        }
        CodexOrchestrationByHandleFileInformation information;
        if (!GetFileInformationByHandle(file, out information))
        {
            throw new Win32Exception(Marshal.GetLastWin32Error());
        }
        return string.Format(
            "{0:X8}:{1:X8}:{2:X8}:{3}",
            information.VolumeSerialNumber,
            information.FileIndexHigh,
            information.FileIndexLow,
            GetFinalPath(file));
    }
}
'@
    }
    try {
        return [CodexOrchestrationNativeFileIdentity]::Describe($Stream.SafeFileHandle)
    }
    catch {
        throw "Cannot capture persisted rollout file identity: $($_.Exception.Message)"
    }
}

function ConvertTo-CodexHex {
    param([Parameter(Mandatory = $true)][byte[]]$Bytes)

    return ([System.BitConverter]::ToString($Bytes)).Replace('-', '').ToLowerInvariant()
}

function Get-CodexLockedFileHash {
    param(
        [Parameter(Mandatory = $true)][string]$SessionRoot,
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][long]$MaxBytes
    )

    if (-not (Test-CodexSafeSessionEvidencePath -SessionRoot $SessionRoot -Path $Path)) {
        return $null
    }
    $Stream = $null
    $Hash = $null
    try {
        $Stream = Open-CodexLockedFile -Path $Path
        $IdentityBeforeHash = Get-CodexLockedFileIdentity -Stream $Stream
        if (
            -not (Test-CodexSafeSessionEvidencePath -SessionRoot $SessionRoot -Path $Path) -or
            $Stream.Length -gt $MaxBytes
        ) {
            return $null
        }
        $Hash = [System.Security.Cryptography.SHA256]::Create()
        $Digest = $Hash.ComputeHash($Stream)
        $IdentityAfterHash = Get-CodexLockedFileIdentity -Stream $Stream
        if (
            -not (Test-CodexSafeSessionEvidencePath -SessionRoot $SessionRoot -Path $Path) -or
            $IdentityBeforeHash -cne $IdentityAfterHash
        ) {
            return $null
        }
        return [pscustomobject]@{
            size = [long]$Stream.Length
            sha256 = ConvertTo-CodexHex -Bytes $Digest
            identity = $IdentityBeforeHash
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

function New-CodexPersistedRolloutReadState {
    return [pscustomobject]@{
        valid = $true
        error = ''
        total_bytes = [long]0
        record_count = 0
        records = [System.Collections.Generic.List[object]]::new()
        json_valid = $true
        structure_valid = $true
        previous_timestamp = [DateTimeOffset]::MinValue
        sha256 = ''
    }
}

function Test-CodexOffsetTimestamp {
    param(
        [Parameter(Mandatory = $true)][AllowEmptyString()][string]$Timestamp,
        [Parameter(Mandatory = $true)][ref]$Value
    )

    if (
        [string]::IsNullOrWhiteSpace($Timestamp) -or
        $Timestamp -cne $Timestamp.Trim() -or
        $Timestamp -notmatch '(?:Z|[+-]\d{2}:\d{2})$'
    ) {
        return $false
    }
    return [DateTimeOffset]::TryParse(
        $Timestamp,
        [System.Globalization.CultureInfo]::InvariantCulture,
        [System.Globalization.DateTimeStyles]::AllowWhiteSpaces,
        $Value
    )
}

function Add-CodexPersistedRolloutLine {
    param(
        [Parameter(Mandatory = $true)][byte[]]$Bytes,
        [Parameter(Mandatory = $true)][pscustomobject]$State,
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$DiagnosticsPath
    )

    $Length = $Bytes.Length
    if ($Length -gt 0 -and $Bytes[$Length - 1] -eq 13) {
        $Length--
    }
    if ($Length -eq 0) {
        return
    }
    try {
        $Utf8 = New-Object System.Text.UTF8Encoding($false, $true)
        $Line = $Utf8.GetString($Bytes, 0, $Length)
    }
    catch {
        $State.valid = $false
        $State.error = 'rollout contains invalid UTF-8'
        return
    }
    if ($Line.Length -gt $script:CodexMaxPersistedRolloutLineChars) {
        $State.valid = $false
        $State.error = 'rollout line exceeds the character limit'
        return
    }
    $State.record_count++
    if ($State.record_count -gt $script:CodexMaxPersistedRolloutRecords) {
        $State.valid = $false
        $State.error = 'rollout exceeds the record limit'
        return
    }
    try {
        $Record = $Line | ConvertFrom-Json -ErrorAction Stop
        $Timestamp = [DateTimeOffset]::MinValue
        if (
            $Record -isnot [pscustomobject] -or
            $Record.type -isnot [string] -or
            $Record.timestamp -isnot [string]
        ) {
            $State.structure_valid = $false
            $State.valid = $false
            $State.error = 'rollout record must be an object with string type and timestamp fields'
            return
        }
        if ($Record.type -ceq 'event_msg' -and $Record.payload -isnot [pscustomobject]) {
            $State.structure_valid = $false
            $State.valid = $false
            $State.error = 'rollout event_msg payload must be an object'
            return
        }
        if (
            -not (Test-CodexOffsetTimestamp -Timestamp $Record.timestamp -Value ([ref]$Timestamp)) -or
            $Timestamp -lt $State.previous_timestamp
        ) {
            $State.structure_valid = $false
            $State.valid = $false
            $State.error = 'rollout contains an invalid, timezone-less, or out-of-order timestamp'
            return
        }
        $State.records.Add($Record)
        $State.previous_timestamp = $Timestamp
    }
    catch {
        $State.json_valid = $false
        $State.valid = $false
        $State.error = 'rollout contains invalid JSON'
    }
}

function Read-CodexPersistedRolloutStream {
    param(
        [Parameter(Mandatory = $true)][System.IO.FileStream]$Stream,
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$DiagnosticsPath
    )

    $State = New-CodexPersistedRolloutReadState
    if ($Stream.Length -gt $script:CodexMaxPersistedRolloutBytes) {
        $State.valid = $false
        $State.error = 'rollout exceeds the total byte limit'
        return $State
    }
    $Buffer = New-Object byte[] 4096
    $Line = New-Object System.IO.MemoryStream
    try {
        while (($Read = $Stream.Read($Buffer, 0, $Buffer.Length)) -gt 0) {
            $State.total_bytes += $Read
            if ($State.total_bytes -gt $script:CodexMaxPersistedRolloutBytes) {
                $State.valid = $false
                $State.error = 'rollout exceeds the total byte limit'
                break
            }
            for ($Index = 0; $Index -lt $Read; $Index++) {
                if ($Buffer[$Index] -eq 10) {
                    Add-CodexPersistedRolloutLine `
                        -Bytes $Line.ToArray() `
                        -State $State `
                        -Path $Path `
                        -DiagnosticsPath $DiagnosticsPath
                    $Line.SetLength(0)
                    if (-not $State.valid) { break }
                    continue
                }
                if ($Line.Length -ge $script:CodexMaxPersistedRolloutLineBytes) {
                    $State.valid = $false
                    $State.error = 'rollout line exceeds the byte limit'
                    break
                }
                $Line.WriteByte($Buffer[$Index])
            }
            if (-not $State.valid) { break }
        }
        if ($State.valid -and $Line.Length -gt 0) {
            Add-CodexPersistedRolloutLine `
                -Bytes $Line.ToArray() `
                -State $State `
                -Path $Path `
                -DiagnosticsPath $DiagnosticsPath
        }
    }
    finally {
        $Line.Dispose()
    }
    if ($State.valid) {
        $Stream.Position = 0
        $Hash = [System.Security.Cryptography.SHA256]::Create()
        try {
            $State.sha256 = ConvertTo-CodexHex -Bytes $Hash.ComputeHash($Stream)
        }
        finally {
            $Hash.Dispose()
        }
    }
    return $State
}

function Test-CodexRolloutPathMayMatchThread {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$ThreadId
    )

    $Name = [System.IO.Path]::GetFileNameWithoutExtension($Path)
    return $Name.IndexOf($ThreadId, [System.StringComparison]::Ordinal) -ge 0
}

function Get-CodexPersistedRollout {
    param(
        [Parameter(Mandatory = $true)][string]$Workspace,
        [Parameter(Mandatory = $true)][string]$SessionRoot,
        [Parameter(Mandatory = $true)][hashtable]$FilesBefore,
        [Parameter(Mandatory = $true)][string]$ThreadId,
        [Parameter(Mandatory = $true)][string]$DiagnosticsPath
    )

    $Candidates = [System.Collections.Generic.List[object]]::new()
    foreach ($Path in Get-CodexSessionFiles -Workspace $Workspace -SessionRoot $SessionRoot) {
        if ($FilesBefore.ContainsKey($Path)) {
            continue
        }
        $SafePath = [System.IO.Path]::GetFullPath($Path)
        $TargetNamedPath = Test-CodexRolloutPathMayMatchThread -Path $SafePath -ThreadId $ThreadId
        $Before = Get-CodexLockedFileHash `
            -SessionRoot $SessionRoot `
            -Path $SafePath `
            -MaxBytes $script:CodexMaxPersistedRolloutBytes
        if ($null -eq $Before) {
            if ($TargetNamedPath) {
                Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Target matching persisted role rollout path or pre-open hash is unsafe: $SafePath"
                return $null
            }
            Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Skipping unavailable unrelated persisted role rollout: $SafePath"
            continue
        }
        $Stream = $null
        try {
            $Stream = Open-CodexLockedFile -Path $SafePath
            $ReadIdentityBefore = Get-CodexLockedFileIdentity -Stream $Stream
            if (-not (Test-CodexSafeSessionEvidencePath -SessionRoot $SessionRoot -Path $SafePath)) {
                if ($TargetNamedPath) {
                    Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Target matching persisted role rollout path changed before open: $SafePath"
                    return $null
                }
                Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Skipping unstable unrelated persisted role rollout: $SafePath"
                continue
            }
            if ($ReadIdentityBefore -cne $Before.identity) {
                if ($TargetNamedPath) {
                    Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Target matching persisted role rollout file identity changed before validation: $SafePath"
                    return $null
                }
                Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Skipping unstable unrelated persisted role rollout: $SafePath"
                continue
            }
            $ReadState = Read-CodexPersistedRolloutStream `
                -Stream $Stream `
                -Path $SafePath `
                -DiagnosticsPath $DiagnosticsPath
            $ReadIdentityAfter = Get-CodexLockedFileIdentity -Stream $Stream
            if (
                -not $ReadState.valid -or
                -not (Test-CodexSafeSessionEvidencePath -SessionRoot $SessionRoot -Path $SafePath) -or
                $ReadState.total_bytes -ne $Before.size -or
                $ReadState.sha256 -cne $Before.sha256 -or
                $ReadIdentityAfter -cne $ReadIdentityBefore -or
                $ReadIdentityAfter -cne $Before.identity
            ) {
                $Reason = if ($ReadState.error) {
                    $ReadState.error
                }
                elseif ($ReadIdentityAfter -cne $ReadIdentityBefore -or $ReadIdentityAfter -cne $Before.identity) {
                    'rollout file identity changed during validation'
                }
                else {
                    'rollout changed during validation'
                }
                if ($TargetNamedPath) {
                    Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Target matching persisted role rollout was rejected: $Reason ($SafePath)"
                    return $null
                }
                Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Skipping unstable unrelated persisted role rollout: $Reason ($SafePath)"
                continue
            }
        }
        catch {
            if ($TargetNamedPath) {
                Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Target matching persisted role rollout could not be opened safely: $SafePath"
                return $null
            }
            Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Skipping unavailable unrelated persisted role rollout: $SafePath"
            continue
        }
        finally {
            if ($Stream) { $Stream.Dispose() }
        }
        $Records = $ReadState.records
        $RolloutJsonValid = $ReadState.json_valid
        $RolloutStructureValid = $ReadState.structure_valid
        $SessionMetadata = @($Records | Where-Object { $_.type -eq 'session_meta' })
        $MetadataForThread = @($SessionMetadata | Where-Object {
            $_.payload -is [pscustomobject] -and
            $_.payload.id -is [string] -and
            -not [string]::IsNullOrWhiteSpace($_.payload.id) -and
            $_.payload.id -ceq $ThreadId
        })
        if ($MetadataForThread.Count -eq 0) {
            if ($TargetNamedPath) {
                Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Target matching persisted role rollout does not bind thread '$ThreadId': $SafePath"
                return $null
            }
            continue
        }
        if (-not $RolloutJsonValid -or -not $RolloutStructureValid) {
            Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Persisted role rollout is malformed for thread '$ThreadId': $SafePath"
            return $null
        }
        $InvalidSessionThreadMetadata = @($SessionMetadata | Where-Object {
            $_.payload -isnot [pscustomobject] -or
            $_.payload.id -isnot [string] -or
            [string]::IsNullOrWhiteSpace($_.payload.id) -or
            $_.payload.session_id -isnot [string] -or
            [string]::IsNullOrWhiteSpace($_.payload.session_id)
        })
        if ($InvalidSessionThreadMetadata.Count -ne 0) {
            Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Persisted role rollout session thread IDs must be nonblank strings: $SafePath"
            return $null
        }
        if ($SessionMetadata.Count -ne 1 -or $MetadataForThread.Count -ne 1) {
            Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Persisted role rollout contains ambiguous session metadata for thread '$ThreadId': $SafePath"
            return $null
        }
        $Meta = $MetadataForThread[0]
        if (
            $Meta.payload.session_id -isnot [string] -or
            [string]::IsNullOrWhiteSpace($Meta.payload.session_id) -or
            $Meta.payload.session_id -cne $ThreadId
        ) {
            Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Persisted role rollout session thread ID does not match thread '$ThreadId': $SafePath"
            return $null
        }
        $MetaTimestamp = [DateTimeOffset]::MinValue
        $PayloadTimestamp = [DateTimeOffset]::MinValue
        if (
            -not (Test-CodexOffsetTimestamp -Timestamp ([string]$Meta.timestamp) -Value ([ref]$MetaTimestamp)) -or
            -not (Test-CodexOffsetTimestamp -Timestamp ([string]$Meta.payload.timestamp) -Value ([ref]$PayloadTimestamp)) -or
            $PayloadTimestamp -gt $MetaTimestamp
        ) {
            Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Persisted role rollout session metadata timestamps are invalid for thread '$ThreadId': $SafePath"
            return $null
        }
        if (
            $Meta.payload.cwd -isnot [string] -or
            [string]::IsNullOrWhiteSpace($Meta.payload.cwd)
        ) {
            Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Persisted role rollout workspace is missing for thread '$ThreadId': $SafePath"
            return $null
        }
        try {
            $RecordedWorkspace = Assert-CodexSafeExistingDirectory `
                -Path $Meta.payload.cwd `
                -Label 'Persisted rollout workspace'
            $RequestedWorkspace = Assert-CodexSafeExistingDirectory `
                -Path $Workspace `
                -Label 'Workspace'
        }
        catch {
            Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Persisted role rollout workspace is unsafe for thread '$ThreadId': $SafePath"
            return $null
        }
        if (-not $RecordedWorkspace.Equals($RequestedWorkspace, [System.StringComparison]::OrdinalIgnoreCase)) {
            Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Persisted role rollout workspace does not match the requested workspace for thread '$ThreadId': $SafePath"
            return $null
        }
        if (
            $null -ne $Meta.payload.PSObject.Properties['is_ephemeral'] -and
            ($Meta.payload.is_ephemeral -isnot [bool] -or [bool]$Meta.payload.is_ephemeral)
        ) {
            Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Persisted role rollout is ephemeral or has invalid ephemeral metadata for thread '$ThreadId': $SafePath"
            return $null
        }
        $Contexts = @($Records | Where-Object type -eq 'turn_context')
        $Completions = @($Records | Where-Object {
            $_.type -eq 'event_msg' -and $_.payload.type -in @('task_complete', 'turn_aborted')
        })
        $ContextsValid = @($Contexts | Where-Object {
            $_.payload -is [pscustomobject] -and
            $_.payload.model -is [string] -and
            $_.payload.effort -is [string] -and
            $_.payload.sandbox_policy -is [pscustomobject] -and
            $_.payload.sandbox_policy.type -is [string]
        }).Count -eq $Contexts.Count
        if ($Contexts.Count -ne 1 -or -not $ContextsValid -or $Completions.Count -ne 1) {
            Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Persisted role rollout contains ambiguous context or completion evidence for thread '$ThreadId': $SafePath"
            return $null
        }
        $Context = $Contexts[0]
        $Completion = $Completions[0]
        $MetaIndex = [System.Array]::IndexOf([object[]]$Records, $Meta)
        $ContextIndex = [System.Array]::IndexOf([object[]]$Records, $Context)
        $CompletionIndex = [System.Array]::IndexOf([object[]]$Records, $Completion)
        if (
            $MetaIndex -lt 0 -or
            $ContextIndex -lt 0 -or
            $CompletionIndex -lt 0 -or
            -not ($MetaIndex -lt $ContextIndex -and $ContextIndex -lt $CompletionIndex)
        ) {
            Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Persisted role rollout evidence records are not chronologically ordered for thread '$ThreadId': $SafePath"
            return $null
        }
        $CompletionTimestamp = [DateTimeOffset]::MinValue
        if (
            -not (Test-CodexOffsetTimestamp -Timestamp ([string]$Completion.timestamp) -Value ([ref]$CompletionTimestamp)) -or
            $CompletionTimestamp -lt $MetaTimestamp
        ) {
            Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Persisted role rollout completion timestamp is invalid for thread '$ThreadId': $SafePath"
            return $null
        }
        $Candidates.Add([pscustomobject]@{
            path = $SafePath
            json_valid = $RolloutJsonValid
            is_ephemeral = $false
            model = [string]$Context.payload.model
            reasoning_effort = [string]$Context.payload.effort
            sandbox = [string]$Context.payload.sandbox_policy.type
            started_at = [string]$Meta.timestamp
            completed_at = [string]$Completion.timestamp
            completion = [string]$Completion.payload.type
        })
    }
    if ($Candidates.Count -gt 1) {
        Add-CodexDiagnostic -Path $DiagnosticsPath -Message "Persisted role rollout is ambiguous: found $($Candidates.Count) fresh matching evidence files for thread '$ThreadId'."
        return $null
    }
    if ($Candidates.Count -eq 1) {
        return $Candidates[0]
    }
    return $null
}
