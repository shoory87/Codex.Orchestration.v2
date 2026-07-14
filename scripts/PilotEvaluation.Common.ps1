function Get-CaseNumbers {
    param([object]$Values)
    $Numbers = @(
        foreach ($Value in @($Values)) {
            foreach ($Part in ([string]$Value -split ',')) {
                [int]$Number = 0
                if (-not [int]::TryParse($Part, [ref]$Number) -or $Number -lt 1 -or $Number -gt 8) {
                    throw "Cases must contain only integers from 1 through 8; received '$Part'."
                }
                $Number
            }
        }
    )
    return $Numbers
}

function Assert-CaseOneBoundaries {
    $BoundaryPath = Join-Path $FixtureDir '01-boundaries.json'
    $Expected = Get-Content -Raw -Encoding UTF8 -LiteralPath $BoundaryPath | ConvertFrom-Json
    if ($Expected.Count -ne 6) {
        throw "Case 01 boundary fixture must contain exactly six entries."
    }
    $Readme = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $Root 'README.md')
    foreach ($Boundary in $Expected) {
        if (-not $Readme.Contains([string]$Boundary)) {
            throw "Case 01 UTF-8 boundary preflight failed: '$Boundary' was not found exactly in README.md."
        }
    }
}

function Get-PilotHostPythonExecutableCandidates {
    $Candidates = [System.Collections.Generic.List[string]]::new()
    $LocalAppData = [Environment]::GetFolderPath([Environment+SpecialFolder]::LocalApplicationData)
    if (-not [string]::IsNullOrWhiteSpace($LocalAppData)) {
        $Candidates.Add((Join-Path $LocalAppData 'Python\bin\python.exe'))
    }

    $PythonCoreRoots = @(
        'Registry::HKEY_LOCAL_MACHINE\SOFTWARE\Python\PythonCore',
        'Registry::HKEY_LOCAL_MACHINE\SOFTWARE\WOW6432Node\Python\PythonCore',
        'Registry::HKEY_CURRENT_USER\SOFTWARE\Python\PythonCore'
    )
    foreach ($PythonCoreRoot in $PythonCoreRoots) {
        if (-not (Test-Path -LiteralPath $PythonCoreRoot)) {
            continue
        }
        try {
            $VersionKeys = @(Get-ChildItem -LiteralPath $PythonCoreRoot -ErrorAction Stop)
        }
        catch {
            continue
        }
        foreach ($VersionKey in $VersionKeys) {
            $InstallPathKey = Join-Path $VersionKey.PSPath 'InstallPath'
            try {
                $InstallPath = Get-Item -LiteralPath $InstallPathKey -ErrorAction Stop
                $ExecutablePath = [string]$InstallPath.GetValue('ExecutablePath')
                if ([string]::IsNullOrWhiteSpace($ExecutablePath)) {
                    $InstallDirectory = [string]$InstallPath.GetValue('')
                    if (-not [string]::IsNullOrWhiteSpace($InstallDirectory)) {
                        $ExecutablePath = Join-Path $InstallDirectory 'python.exe'
                    }
                }
                if (-not [string]::IsNullOrWhiteSpace($ExecutablePath)) {
                    $Candidates.Add($ExecutablePath)
                }
            }
            catch {
                continue
            }
        }
    }

    $AppPathKeys = @(
        'Registry::HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\python.exe',
        'Registry::HKEY_CURRENT_USER\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\python.exe'
    )
    foreach ($AppPathKey in $AppPathKeys) {
        try {
            $AppPath = Get-Item -LiteralPath $AppPathKey -ErrorAction Stop
            $ExecutablePath = [string]$AppPath.GetValue('')
            if (-not [string]::IsNullOrWhiteSpace($ExecutablePath)) {
                $Candidates.Add($ExecutablePath)
            }
        }
        catch {
            continue
        }
    }

    return @($Candidates | Select-Object -Unique)
}

function Test-PilotTrustedPythonPublisher {
    param([Parameter(Mandatory = $true)][string]$Path)

    try {
        $Signature = Get-AuthenticodeSignature -LiteralPath $Path -ErrorAction Stop
        if ([string]$Signature.Status -cne 'Valid' -or $null -eq $Signature.SignerCertificate) {
            return $false
        }
        $Publisher = $Signature.SignerCertificate.GetNameInfo(
            [System.Security.Cryptography.X509Certificates.X509NameType]::SimpleName,
            $false
        )
        return $Publisher -ceq 'Python Software Foundation'
    }
    catch {
        return $false
    }
}

function Resolve-PilotTrustedPythonExecutable {
    param(
        [Parameter(Mandatory = $true)][string]$Workspace,
        [string]$ControllerDirectory = (Get-Location).Path
    )

    $WorkspacePhysicalPath = Get-CodexPhysicalExistingPath -Path $Workspace -Label 'Pilot workspace'
    $ControllerPhysicalPath = Get-CodexPhysicalExistingPath -Path $ControllerDirectory -Label 'Pilot controller current directory'
    $Candidates = @(Get-PilotHostPythonExecutableCandidates)
    $Rejected = [System.Collections.Generic.List[string]]::new()

    foreach ($Candidate in $Candidates) {
        $CandidatePath = [string]$Candidate
        if ([string]::IsNullOrWhiteSpace($CandidatePath)) {
            continue
        }
        try {
            $PhysicalPath = Get-CodexPhysicalRegularFilePath -Path $CandidatePath -Label 'Python executable'
            if (Test-CodexPathIsWithin -Root $WorkspacePhysicalPath -Candidate $PhysicalPath) {
                $Rejected.Add("$CandidatePath is within the workspace")
                continue
            }
            if (Test-CodexPathIsWithin -Root $ControllerPhysicalPath -Candidate $PhysicalPath) {
                $Rejected.Add("$CandidatePath is within the controller current directory")
                continue
            }
            if (-not (Test-PilotTrustedPythonPublisher -Path $PhysicalPath)) {
                $Rejected.Add("$CandidatePath does not have a valid Python Software Foundation signature")
                continue
            }
            return $PhysicalPath
        }
        catch {
            $Rejected.Add("${CandidatePath}: $($_.Exception.Message)")
        }
    }

    $Detail = if ($Rejected.Count -gt 0) { " Rejected candidates: $($Rejected -join '; ')" } else { '' }
    throw "No trusted Python executable signed by Python Software Foundation is available from known host installation sources outside the workspace and controller current directory.$Detail"
}

function Get-PilotPythonExecutable {
    param(
        [Parameter(Mandatory = $true)][string]$Workspace,
        [string]$ControllerDirectory = (Get-Location).Path
    )

    return Resolve-PilotTrustedPythonExecutable `
        -Workspace $Workspace `
        -ControllerDirectory $ControllerDirectory
}

function Add-PilotPythonExecutableInstruction {
    param(
        [Parameter(Mandatory = $true)][string]$TaskPrompt,
        [Parameter(Mandatory = $true)][string]$PythonExecutable
    )
    return @(
        $TaskPrompt.TrimEnd()
        ''
        'Windows Python execution requirement:'
        "Use the literal executable `"$PythonExecutable`" for every required Python command."
        "Preserve each command's arguments and order; replace only its leading python or py alias."
    ) -join [Environment]::NewLine
}

function Add-PilotArtifactCollectionInstruction {
    param([Parameter(Mandatory = $true)][string]$TaskPrompt)
    return @(
        $TaskPrompt.TrimEnd()
        ''
        'Pilot artifact rule:'
        'The evaluator intentionally collects ignored work/case-* artifacts.'
        'Do not treat their absence from Git status or Git diff as a defect, and do not stage them.'
        'Review the required files and validation commands directly.'
    ) -join [Environment]::NewLine
}

function Initialize-PilotCaseFixture {
    param(
        [Parameter(Mandatory = $true)][int]$Case,
        [Parameter(Mandatory = $true)][string]$Workspace
    )
    if ($Case -ne 7) { return }
    $CasePath = Join-Path $Workspace 'work\case-07'
    New-Item -ItemType Directory -Force -Path $CasePath | Out-Null
    $Fixture = @'
class Cache:
    def __init__(self):
        self._records = {}
        self._cache = {}

    def update(self, key, value):
        self._records[key] = value

    def get(self, key):
        if key not in self._cache:
            self._cache[key] = self._records[key]
        return self._cache[key]
'@
    $Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText((Join-Path $CasePath 'cache.py'), $Fixture, $Utf8NoBom)
}

function New-IsolatedWorkspace {
    param(
        [Parameter(Mandatory = $true)][string]$Destination,
        [Parameter(Mandatory = $true)][string]$OwnedRoot
    )

    $DestinationPath = [System.IO.Path]::GetFullPath($Destination)
    $OwnedPrefix = [System.IO.Path]::GetFullPath($OwnedRoot) + [System.IO.Path]::DirectorySeparatorChar
    if (-not $DestinationPath.StartsWith($OwnedPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Unsafe isolated workspace path: $DestinationPath"
    }
    $SourceStatus = @(& git -C $Root status --porcelain)
    if ($LASTEXITCODE -ne 0) {
        throw 'Unable to inspect source Git status.'
    }
    if ($SourceStatus.Count -ne 0) {
        throw 'Source worktree must be clean before pilot evaluation.'
    }
    & git clone --local --no-hardlinks --quiet $Root $DestinationPath
    if ($LASTEXITCODE -ne 0) {
        throw "Unable to create isolated local clone at $DestinationPath."
    }
    & git -C $DestinationPath checkout --detach --quiet HEAD
    if ($LASTEXITCODE -ne 0) {
        throw "Unable to detach isolated local clone at $DestinationPath."
    }
    if (-not (Test-PilotSafeExistingDirectory -Path $DestinationPath)) {
        throw "Isolated workspace is unsafe after clone: $DestinationPath"
    }
}

function Get-SessionFiles {
    param([string]$SessionRoot)
    if (-not (Test-Path -LiteralPath $SessionRoot)) {
        return @()
    }
    return @(Get-ChildItem -LiteralPath $SessionRoot -Filter '*.jsonl' -File -Recurse | ForEach-Object FullName)
}

function Add-PilotPhaseDiagnostic {
    param(
        [Parameter(Mandatory = $true)][string]$ArtifactRoot,
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$Mode,
        [Parameter(Mandatory = $true)][string]$CaseName,
        [Parameter(Mandatory = $true)][string]$Route,
        [Parameter(Mandatory = $true)][string]$Phase,
        [Parameter(Mandatory = $true)][double]$ElapsedMilliseconds,
        [AllowEmptyString()][string]$ExitCode = '',
        [int]$EventCount = -1
    )

    Assert-PilotSafeCandidateFile -Root $ArtifactRoot -Path $Path
    $Fields = [System.Collections.Generic.List[string]]::new()
    $Fields.Add('utc=' + [DateTime]::UtcNow.ToString('O'))
    $Fields.Add('elapsed_ms=' + $ElapsedMilliseconds.ToString('F3', [System.Globalization.CultureInfo]::InvariantCulture))
    $Fields.Add("mode=$Mode")
    $Fields.Add("case=$CaseName")
    $Fields.Add("route=$Route")
    $Fields.Add("phase=$Phase")
    if (-not [string]::IsNullOrWhiteSpace($ExitCode)) {
        $Fields.Add("exit_code=$ExitCode")
    }
    if ($EventCount -ge 0) {
        $Fields.Add("event_count=$EventCount")
    }
    Add-Content -Encoding UTF8 -LiteralPath $Path -Value ($Fields -join ' ')
}

function Test-EventStream {
    param(
        [string]$EventsPath,
        [string]$DiagnosticsPath,
        [bool]$AllowMissingTerminalThreadId = $false,
        [bool]$RequireExactlyOneRole = $false
    )
    $Valid = $true
    $ParentThreadId = ''
    $ActiveThreadId = ''
    $EventCount = 0
    $LineNumber = 0
    $ThreadStartedCount = 0
    $TurnCompletedCount = 0
    $LastEventType = ''
    $AwaitingNextStartedOrEnd = $false
    foreach ($Line in Get-Content -LiteralPath $EventsPath) {
        $LineNumber++
        if ([string]::IsNullOrWhiteSpace($Line)) {
            continue
        }
        $EventCount++
        try {
            $Event = $Line | ConvertFrom-Json -ErrorAction Stop
            $EventType = [string]$Event.type
            $LastEventType = $EventType
            if ($EventType -eq 'thread.started') {
                $ThreadStartedCount++
                if (-not [string]::IsNullOrWhiteSpace($ActiveThreadId)) {
                    $Valid = $false
                    Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value 'Codex emitted a thread.started event before the prior role reached turn.completed.'
                }
                $ThreadIdProperty = $Event.PSObject.Properties['thread_id']
                if (
                    $null -eq $ThreadIdProperty -or
                    $ThreadIdProperty.Value -isnot [string] -or
                    [string]::IsNullOrWhiteSpace($ThreadIdProperty.Value)
                ) {
                    $Valid = $false
                    Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value 'Codex emitted a thread.started event without a thread ID.'
                }
                else {
                    $ActiveThreadId = $ThreadIdProperty.Value
                    if ($ThreadStartedCount -eq 1) {
                        $ParentThreadId = $ActiveThreadId
                    }
                }
                $AwaitingNextStartedOrEnd = $false
            }
            elseif ($EventType -eq 'turn.completed') {
                $TurnCompletedCount++
                if ([string]::IsNullOrWhiteSpace($ActiveThreadId)) {
                    $Valid = $false
                    Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value 'Codex emitted turn.completed without a preceding thread.started event.'
                }
                $ThreadIdProperty = $Event.PSObject.Properties['thread_id']
                if ($null -eq $ThreadIdProperty) {
                    if (-not $AllowMissingTerminalThreadId) {
                        $Valid = $false
                        Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value 'Codex turn.completed event must include a nonblank thread ID without strict persisted rollout binding.'
                    }
                }
                else {
                    if (
                        $ThreadIdProperty.Value -isnot [string] -or
                        [string]::IsNullOrWhiteSpace($ThreadIdProperty.Value)
                    ) {
                        $Valid = $false
                        Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value 'Codex turn.completed thread ID must be a nonblank string when present.'
                    }
                    elseif ($ThreadIdProperty.Value -cne $ActiveThreadId) {
                        $Valid = $false
                        Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value 'Codex turn.completed thread ID does not match thread.started.'
                    }
                }
                $ActiveThreadId = ''
                $AwaitingNextStartedOrEnd = $true
            }
            elseif ($AwaitingNextStartedOrEnd) {
                $Valid = $false
                Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value 'Codex emitted an event after turn.completed before the next thread.started event.'
            }
        }
        catch {
            $Valid = $false
            Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value "Invalid JSON stdout line $LineNumber."
        }
    }
    if ($EventCount -eq 0) {
        $Valid = $false
        Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value 'Codex emitted no JSON events.'
    }
    if ($ThreadStartedCount -eq 0) {
        $Valid = $false
        Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value 'Codex did not emit a thread.started event.'
    }
    if ([string]::IsNullOrWhiteSpace($ParentThreadId)) {
        $Valid = $false
        Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value 'Codex did not emit a thread.started ID.'
    }
    if ($RequireExactlyOneRole -and ($ThreadStartedCount -ne 1 -or $TurnCompletedCount -ne 1)) {
        $Valid = $false
        Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value "Codex baseline stream must emit exactly one thread.started and one terminal turn.completed event; observed $ThreadStartedCount starts and $TurnCompletedCount terminal events."
    }
    if ($TurnCompletedCount -ne $ThreadStartedCount) {
        $Valid = $false
        Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value "Codex must emit exactly one terminal turn.completed event for each thread.started event; observed $TurnCompletedCount terminal events for $ThreadStartedCount starts."
    }
    elseif (-not [string]::IsNullOrWhiteSpace($ActiveThreadId) -or $LastEventType -ne 'turn.completed') {
        $Valid = $false
        Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value 'Codex terminal turn.completed event is not the final event after the last thread.started.'
    }
    return [pscustomobject]@{
        valid = $Valid
        parent_thread_id = $ParentThreadId
        event_count = $EventCount
    }
}

function Test-FinalResponse {
    param([string]$FinalPath)

    if (-not (Test-Path -LiteralPath $FinalPath -PathType Leaf)) {
        return $false
    }
    $Content = Get-Content -Raw -Encoding UTF8 -LiteralPath $FinalPath
    return -not [string]::IsNullOrWhiteSpace($Content)
}
