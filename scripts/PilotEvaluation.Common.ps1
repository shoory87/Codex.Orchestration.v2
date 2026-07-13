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

function Get-PilotPythonExecutable {
    $Output = @(& python -c 'import sys; print(sys.executable)')
    if ($LASTEXITCODE -ne 0 -or $Output.Count -ne 1 -or [string]::IsNullOrWhiteSpace([string]$Output[0])) {
        throw 'Unable to resolve the host Python executable for pilot evaluation.'
    }
    $Resolved = (Resolve-Path -LiteralPath ([string]$Output[0]) -ErrorAction Stop).Path
    if (-not (Test-Path -LiteralPath $Resolved -PathType Leaf)) {
        throw "Resolved Python executable is not a file: $Resolved"
    }
    return [System.IO.Path]::GetFullPath($Resolved)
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

function Test-EventStream {
    param(
        [string]$EventsPath,
        [string]$DiagnosticsPath
    )
    $Valid = $true
    $ParentThreadId = ''
    $EventCount = 0
    $LineNumber = 0
    $ThreadStartedCount = 0
    $TurnCompletedCount = 0
    $ThreadStartedIndex = -1
    $TurnCompletedIndex = -1
    $LastEventType = ''
    $TerminalThreadIds = [System.Collections.Generic.List[string]]::new()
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
                if ($ThreadStartedIndex -lt 0) {
                    $ThreadStartedIndex = $EventCount
                }
                $CandidateThreadId = [string]$Event.thread_id
                if ([string]::IsNullOrWhiteSpace($CandidateThreadId)) {
                    $Valid = $false
                    Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value 'Codex emitted a thread.started event without a thread ID.'
                }
                elseif ($ThreadStartedCount -eq 1) {
                    $ParentThreadId = $CandidateThreadId
                }
            }
            elseif ($EventType -eq 'turn.completed') {
                $TurnCompletedCount++
                if ($TurnCompletedIndex -lt 0) {
                    $TurnCompletedIndex = $EventCount
                }
                $ThreadIdProperty = $Event.PSObject.Properties['thread_id']
                if ($null -eq $ThreadIdProperty) {
                    $Valid = $false
                    Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value 'Codex turn.completed event must include a nonblank thread ID.'
                }
                else {
                    $TerminalThreadIds.Add([string]$ThreadIdProperty.Value)
                }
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
    if ($ThreadStartedCount -ne 1) {
        $Valid = $false
        Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value "Codex must emit exactly one thread.started event; observed $ThreadStartedCount."
    }
    if ([string]::IsNullOrWhiteSpace($ParentThreadId)) {
        $Valid = $false
        Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value 'Codex did not emit a thread.started ID.'
    }
    if ($TurnCompletedCount -ne 1) {
        $Valid = $false
        Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value "Codex must emit exactly one terminal turn.completed event; observed $TurnCompletedCount."
    }
    elseif ($TurnCompletedIndex -le $ThreadStartedIndex -or $LastEventType -ne 'turn.completed') {
        $Valid = $false
        Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value 'Codex terminal turn.completed event is not the final event after thread.started.'
    }
    elseif ($TerminalThreadIds.Count -ne 1 -or [string]::IsNullOrWhiteSpace($TerminalThreadIds[0])) {
        $Valid = $false
        Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value 'Codex turn.completed event must include exactly one nonblank thread ID.'
    }
    elseif ($TerminalThreadIds[0] -ne $ParentThreadId) {
        $Valid = $false
        Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value 'Codex turn.completed thread ID does not match thread.started.'
    }
    return [pscustomobject]@{
        valid = $Valid
        parent_thread_id = $ParentThreadId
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
