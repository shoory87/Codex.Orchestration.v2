[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Workspace,
    [Parameter(Mandatory = $true)][AllowEmptyString()][string]$Route,
    [Parameter(Mandatory = $true)][string]$TaskPrompt,
    [Parameter(Mandatory = $true)][string]$OutputDirectory,
    [ValidateSet('local', 'web')][string]$ResearchScope = 'local'
)

$ErrorActionPreference = 'Stop'
$RuntimePath = Join-Path $PSScriptRoot '..\plugins\codex-orchestration-v2\skills\codex-orchestrator-v2\scripts\run_orchestration.py'
$RuntimePath = (Resolve-Path -LiteralPath $RuntimePath -ErrorAction Stop).Path
$TaskFile = Join-Path ([System.IO.Path]::GetTempPath()) ("codex-orchestration-{0}.task" -f [Guid]::NewGuid().ToString('N'))
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$EngineExitCode = 1
$PreviousBytecodeSetting = [Environment]::GetEnvironmentVariable('PYTHONDONTWRITEBYTECODE', 'Process')

try {
    [Environment]::SetEnvironmentVariable('PYTHONDONTWRITEBYTECODE', '1', 'Process')
    [System.IO.File]::WriteAllText($TaskFile, $TaskPrompt, $Utf8NoBom)
    $Arguments = @(
        $RuntimePath,
        '--workspace', $Workspace,
        '--route', $Route,
        '--task-file', $TaskFile,
        '--output-directory', $OutputDirectory,
        '--research-scope', $ResearchScope
    )
    if ($Route -ne 'orchestrated') {
        $Arguments += @('--compatibility-profile', 'powershell-legacy')
    }
    & python @Arguments
    $EngineExitCode = $LASTEXITCODE
}
finally {
    [Environment]::SetEnvironmentVariable(
        'PYTHONDONTWRITEBYTECODE',
        $PreviousBytecodeSetting,
        'Process'
    )
    if (Test-Path -LiteralPath $TaskFile) {
        Remove-Item -LiteralPath $TaskFile -Force
    }
}

exit $EngineExitCode
