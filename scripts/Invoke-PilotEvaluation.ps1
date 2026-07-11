[CmdletBinding()]
param(
    [ValidateSet('baseline', 'orchestrated', 'all')]
    [string]$Mode = 'all',
    [object]$Cases = (1..8)
)

$ErrorActionPreference = 'Stop'
$CaseNumbers = @(
    foreach ($CaseValue in @($Cases)) {
        foreach ($CasePart in ([string]$CaseValue -split ',')) {
            [int]$CaseNumber = 0
            if (-not [int]::TryParse($CasePart, [ref]$CaseNumber) -or $CaseNumber -lt 1 -or $CaseNumber -gt 8) {
                throw "Cases must contain only integers from 1 through 8; received '$CasePart'."
            }
            $CaseNumber
        }
    }
)
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$PromptDir = Join-Path $Root 'tests\pilot-prompts'
$ResultDir = Join-Path $Root 'work\pilot-results'
New-Item -ItemType Directory -Force -Path $ResultDir | Out-Null

python (Join-Path $Root 'scripts\validate_orchestration.py') --root $Root --scope all
if ($LASTEXITCODE -ne 0) {
    throw 'Static orchestration contract validation failed.'
}

$FeatureLine = codex features list | Select-String '^multi_agent\s+stable\s+true$'
if (-not $FeatureLine) {
    throw 'Codex multi_agent must be stable and enabled.'
}

$Modes = if ($Mode -eq 'all') { @('baseline', 'orchestrated') } else { @($Mode) }
$Rows = [System.Collections.Generic.List[object]]::new()

foreach ($CurrentMode in $Modes) {
    foreach ($Case in $CaseNumbers) {
        $CasePrefix = '{0:D2}-' -f $Case
        $PromptFile = Get-ChildItem -LiteralPath $PromptDir -Filter "$CasePrefix*.txt" -File
        if ($PromptFile.Count -ne 1) {
            throw "Expected one prompt for case $Case, found $($PromptFile.Count)."
        }

        $CaseName = [System.IO.Path]::GetFileNameWithoutExtension($PromptFile.Name)
        $TaskPrompt = Get-Content -Raw -Encoding UTF8 -LiteralPath $PromptFile.FullName
        if ($CurrentMode -eq 'baseline') {
            $FullPrompt = "Do not spawn or use subagents. Complete this task directly as a single Sol agent.`n`n$TaskPrompt"
            $ExtraArgs = @('--sandbox', 'workspace-write', '--model', 'gpt-5.6-sol', '-c', 'model_reasoning_effort="high"')
        }
        else {
            $FullPrompt = "Use `$codex-orchestrator for this task and follow it exactly.`n`n$TaskPrompt"
            $ExtraArgs = @()
        }

        $BaseName = "$CurrentMode-$CaseName"
        $EventsPath = Join-Path $ResultDir "$BaseName.jsonl"
        $FinalPath = Join-Path $ResultDir "$BaseName-final.txt"
        $Stopwatch = [System.Diagnostics.Stopwatch]::StartNew()

        $PreviousErrorActionPreference = $ErrorActionPreference
        try {
            $ErrorActionPreference = 'Continue'
            $FullPrompt | & codex exec --cd $Root --ephemeral --json --output-last-message $FinalPath @ExtraArgs '-' 2>&1 |
                Set-Content -Encoding UTF8 -LiteralPath $EventsPath
            $ExitCode = $LASTEXITCODE
        }
        finally {
            $ErrorActionPreference = $PreviousErrorActionPreference
        }
        $Stopwatch.Stop()

        $Rows.Add([pscustomobject]@{
            mode = $CurrentMode
            case = $CaseName
            exit_code = $ExitCode
            elapsed_seconds = [math]::Round($Stopwatch.Elapsed.TotalSeconds, 2)
            events = $EventsPath
            final = $FinalPath
        })

        if ($ExitCode -ne 0) {
            Write-Warning "$BaseName exited with code $ExitCode. Inspect $EventsPath."
        }
    }
}

$SummaryPath = Join-Path $ResultDir 'summary.csv'
$Rows | Export-Csv -NoTypeInformation -Encoding UTF8 -LiteralPath $SummaryPath
Write-Host "Pilot results: $SummaryPath"
