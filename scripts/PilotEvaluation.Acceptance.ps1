# Deterministically calculate the pilot release acceptance gate from summary rows.
$script:PilotAcceptanceSchemaVersion = 2
$script:PilotAcceptanceSmokeCases = @(1, 3, 7)
$script:PilotAcceptanceFullCases = @(1..8)
$script:PilotAcceptanceProfileRoles = @('deep-reasoner', 'worker', 'runner', 'reviewer')
$script:PilotAcceptanceBaselineTuple = [pscustomobject]@{
    model = 'gpt-5.6-sol'
    reasoning_effort = 'high'
    sandbox = 'workspace-write'
    profile_override = $false
}
$script:PilotAcceptanceRequiredFields = @(
    'mode', 'case', 'exit_code', 'elapsed_seconds', 'event_validation_ok',
    'final_validation_ok', 'telemetry_validation_ok', 'case_validation_ok',
    'recovery_count', 'telemetry', 'orchestrated_profile_name',
    'orchestrated_profile_sha256', 'orchestrated_profile_tuples',
    'baseline_model', 'baseline_reasoning_effort', 'baseline_sandbox',
    'baseline_profile_override'
)

function Get-PilotAcceptanceProperty {
    param(
        [AllowNull()]$Value,
        [Parameter(Mandatory = $true)][string]$Name
    )
    if ($null -eq $Value) {
        return $null
    }
    $Property = $Value.PSObject.Properties[$Name]
    if ($null -eq $Property) {
        return $null
    }
    return $Property.Value
}

function ConvertTo-PilotAcceptanceBoolean {
    param([AllowNull()]$Value)
    if ($Value -is [bool]) {
        return [bool]$Value
    }
    if ($Value -is [string]) {
        if ($Value -ceq 'True') {
            return $true
        }
        if ($Value -ceq 'False') {
            return $false
        }
    }
    return $null
}

function Get-PilotAcceptanceInteger {
    param([AllowNull()]$Value)
    $Parsed = 0
    if ([int]::TryParse(
            [string]$Value,
            [System.Globalization.NumberStyles]::Integer,
            [System.Globalization.CultureInfo]::InvariantCulture,
            [ref]$Parsed
        )) {
        return $Parsed
    }
    return $null
}

function Get-PilotAcceptanceDuration {
    param([AllowNull()]$Value)
    $Parsed = 0.0
    if (-not [double]::TryParse(
            [string]$Value,
            [System.Globalization.NumberStyles]::Float,
            [System.Globalization.CultureInfo]::InvariantCulture,
            [ref]$Parsed
        )) {
        return $null
    }
    if ([double]::IsNaN($Parsed) -or [double]::IsInfinity($Parsed) -or $Parsed -le 0.0) {
        return $null
    }
    return $Parsed
}

function Get-PilotAcceptanceCaseNumber {
    param([AllowNull()]$Value)
    if ([string]$Value -notmatch '^0?([1-8])(?:-|$)') {
        return $null
    }
    return [int]$Matches[1]
}

function Get-PilotAcceptanceHash {
    param([Parameter(Mandatory = $true)][AllowEmptyString()][string]$Text)
    $Hasher = [System.Security.Cryptography.SHA256]::Create()
    try {
        $Bytes = [System.Text.Encoding]::UTF8.GetBytes($Text)
        return ([System.BitConverter]::ToString($Hasher.ComputeHash($Bytes))).Replace('-', '').ToLowerInvariant()
    }
    finally {
        $Hasher.Dispose()
    }
}

function Test-PilotAcceptanceSha {
    param([AllowNull()]$Value)
    return $Value -is [string] -and $Value -cmatch '^[0-9a-f]{40}$'
}

function Test-PilotAcceptanceSha256 {
    param([AllowNull()]$Value)
    return $Value -is [string] -and $Value -cmatch '^[0-9a-f]{64}$'
}

function Test-PilotAcceptanceIntegerValue {
    param([AllowNull()]$Value)
    return $Value -is [byte] -or $Value -is [sbyte] -or $Value -is [int16] -or $Value -is [uint16] -or
        $Value -is [int32] -or $Value -is [uint32] -or $Value -is [int64] -or $Value -is [uint64]
}

function Test-PilotAcceptanceNumber {
    param([AllowNull()]$Value)
    if ($Value -isnot [System.ValueType] -or $Value -is [bool]) {
        return $false
    }
    $Number = 0.0
    if (-not [double]::TryParse(
            [string]$Value,
            [System.Globalization.NumberStyles]::Float,
            [System.Globalization.CultureInfo]::InvariantCulture,
            [ref]$Number
        )) {
        return $false
    }
    return -not [double]::IsNaN($Number) -and -not [double]::IsInfinity($Number)
}

function Get-PilotAcceptanceFileHash {
    param([Parameter(Mandatory = $true)][string]$Path)
    try {
        return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path -ErrorAction Stop).Hash.ToLowerInvariant()
    }
    catch {
        return $null
    }
}

function Test-PilotAcceptancePropertySet {
    param(
        [AllowNull()]$Value,
        [Parameter(Mandatory = $true)][string[]]$Expected
    )
    if ($Value -isnot [pscustomobject]) {
        return $false
    }
    $Names = @($Value.PSObject.Properties.Name)
    return $Names.Count -eq $Expected.Count -and @($Names | Sort-Object) -join ',' -ceq @($Expected | Sort-Object) -join ','
}

function Get-PilotAcceptanceRoleProfileEvidence {
    param(
        [Parameter(Mandatory = $true)][string]$ProfileRoot,
        [AllowNull()][object]$ResolvedPilotRoleProfile
    )

    try {
        $CanonicalProfile = Resolve-PilotCanonicalRoleProfile `
            -Root $ProfileRoot `
            -ResolvedPilotRoleProfile $ResolvedPilotRoleProfile
    }
    catch {
        return [pscustomobject]@{ valid = $false; name = ''; sha256 = ''; tuples = @() }
    }
    if (
        $CanonicalProfile.name -isnot [string] -or
        [string]::IsNullOrWhiteSpace([string]$CanonicalProfile.name) -or
        -not (Test-PilotAcceptanceSha256 -Value $CanonicalProfile.sha256)
    ) {
        return [pscustomobject]@{ valid = $false; name = ''; sha256 = ''; tuples = @() }
    }
    $Tuples = [System.Collections.Generic.List[object]]::new()
    $Roles = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::Ordinal)
    foreach ($Tuple in @($CanonicalProfile.tuples)) {
        if (
            $Tuple.role -isnot [string] -or
            $Tuple.model -isnot [string] -or
            $Tuple.reasoning_effort -isnot [string] -or
            [string]::IsNullOrWhiteSpace([string]$Tuple.role) -or
            [string]::IsNullOrWhiteSpace([string]$Tuple.model) -or
            [string]::IsNullOrWhiteSpace([string]$Tuple.reasoning_effort) -or
            $Tuple.role -cnotin $script:PilotAcceptanceProfileRoles -or
            -not $Roles.Add([string]$Tuple.role)
        ) {
            return [pscustomobject]@{ valid = $false; name = ''; sha256 = ''; tuples = @() }
        }
        $Tuples.Add([pscustomobject]@{
            role = [string]$Tuple.role
            model = [string]$Tuple.model
            reasoning_effort = [string]$Tuple.reasoning_effort
        })
    }
    if ($Tuples.Count -ne $script:PilotAcceptanceProfileRoles.Count) {
        return [pscustomobject]@{ valid = $false; name = ''; sha256 = ''; tuples = @() }
    }
    for ($Index = 0; $Index -lt $script:PilotAcceptanceProfileRoles.Count; $Index++) {
        if ($Tuples[$Index].role -cne $script:PilotAcceptanceProfileRoles[$Index]) {
            return [pscustomobject]@{ valid = $false; name = ''; sha256 = ''; tuples = @() }
        }
    }
    return [pscustomobject]@{
        valid = $true
        name = [string]$CanonicalProfile.name
        sha256 = [string]$CanonicalProfile.sha256
        tuples = @($Tuples)
    }
}

function Get-PilotAcceptanceProfileTupleJson {
    param([Parameter(Mandatory = $true)][pscustomobject]$ProfileEvidence)

    if (-not $ProfileEvidence.valid) {
        return ''
    }
    return (@($ProfileEvidence.tuples) | ConvertTo-Json -Depth 4 -Compress)
}

function Test-PilotAcceptanceProfileTupleSet {
    param(
        [AllowNull()]$Actual,
        [Parameter(Mandatory = $true)][pscustomobject]$Expected
    )

    if ($Actual -isnot [System.Array] -or $Actual.Count -ne $Expected.tuples.Count) {
        return $false
    }
    for ($Index = 0; $Index -lt $Expected.tuples.Count; $Index++) {
        $ActualTuple = $Actual[$Index]
        $ExpectedTuple = $Expected.tuples[$Index]
        if (
            -not (Test-PilotAcceptancePropertySet -Value $ActualTuple -Expected @('role', 'model', 'reasoning_effort')) -or
            $ActualTuple.role -cne $ExpectedTuple.role -or
            $ActualTuple.model -cne $ExpectedTuple.model -or
            $ActualTuple.reasoning_effort -cne $ExpectedTuple.reasoning_effort
        ) {
            return $false
        }
    }
    return $true
}

function Test-PilotAcceptanceProfileRowEvidence {
    param(
        [Parameter(Mandatory = $true)][object]$Row,
        [Parameter(Mandatory = $true)][string]$Mode,
        [Parameter(Mandatory = $true)][pscustomobject]$ProfileEvidence
    )

    $Name = Get-PilotAcceptanceProperty -Value $Row -Name 'orchestrated_profile_name'
    $Hash = Get-PilotAcceptanceProperty -Value $Row -Name 'orchestrated_profile_sha256'
    $TuplesText = Get-PilotAcceptanceProperty -Value $Row -Name 'orchestrated_profile_tuples'
    $BaselineModel = Get-PilotAcceptanceProperty -Value $Row -Name 'baseline_model'
    $BaselineEffort = Get-PilotAcceptanceProperty -Value $Row -Name 'baseline_reasoning_effort'
    $BaselineSandbox = Get-PilotAcceptanceProperty -Value $Row -Name 'baseline_sandbox'
    $BaselineOverride = ConvertTo-PilotAcceptanceBoolean -Value (Get-PilotAcceptanceProperty -Value $Row -Name 'baseline_profile_override')
    if ($Mode -ceq 'baseline') {
        return $Name -ceq '' -and $Hash -ceq '' -and $TuplesText -ceq '' -and
            $BaselineModel -ceq $script:PilotAcceptanceBaselineTuple.model -and
            $BaselineEffort -ceq $script:PilotAcceptanceBaselineTuple.reasoning_effort -and
            $BaselineSandbox -ceq $script:PilotAcceptanceBaselineTuple.sandbox -and
            $BaselineOverride -eq $false
    }
    if (
        $Name -cne $ProfileEvidence.name -or
        $Hash -cne $ProfileEvidence.sha256 -or
        $BaselineModel -cne '' -or $BaselineEffort -cne '' -or
        $BaselineSandbox -cne '' -or $null -ne $BaselineOverride
    ) {
        return $false
    }
    try {
        $Tuples = $TuplesText | ConvertFrom-Json -ErrorAction Stop
        return Test-PilotAcceptanceProfileTupleSet -Actual @($Tuples) -Expected $ProfileEvidence
    }
    catch {
        return $false
    }
}

function Test-PilotAcceptanceRoleProfilesArtifact {
    param(
        [AllowNull()]$Value,
        [Parameter(Mandatory = $true)][pscustomobject]$ProfileEvidence
    )

    if (
        -not $ProfileEvidence.valid -or
        -not (Test-PilotAcceptancePropertySet -Value $Value -Expected @('baseline', 'orchestrated'))
    ) {
        return $false
    }
    $Baseline = Get-PilotAcceptanceProperty -Value $Value -Name 'baseline'
    $Orchestrated = Get-PilotAcceptanceProperty -Value $Value -Name 'orchestrated'
    if (
        -not (Test-PilotAcceptancePropertySet -Value $Baseline -Expected @('model', 'reasoning_effort', 'sandbox', 'profile_override')) -or
        $Baseline.model -cne $script:PilotAcceptanceBaselineTuple.model -or
        $Baseline.reasoning_effort -cne $script:PilotAcceptanceBaselineTuple.reasoning_effort -or
        $Baseline.sandbox -cne $script:PilotAcceptanceBaselineTuple.sandbox -or
        $Baseline.profile_override -isnot [bool] -or $Baseline.profile_override -ne $false
    ) {
        return $false
    }
    if (
        -not (Test-PilotAcceptancePropertySet -Value $Orchestrated -Expected @('name', 'sha256', 'tuples')) -or
        $Orchestrated.name -cne $ProfileEvidence.name -or
        $Orchestrated.sha256 -cne $ProfileEvidence.sha256
    ) {
        return $false
    }
    return Test-PilotAcceptanceProfileTupleSet -Actual @($Orchestrated.tuples) -Expected $ProfileEvidence
}

function Get-PilotAcceptanceSummaryInput {
    param(
        [AllowEmptyCollection()][object[]]$Rows = @(),
        [Parameter(Mandatory = $true)][AllowEmptyString()][string]$Path,
        [Parameter(Mandatory = $true)][string]$CommitSha,
        [AllowEmptyString()][string]$SafeRoot = '',
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][System.Collections.Generic.List[string]]$Errors
    )
    $CanonicalRows = Get-PilotAcceptanceCanonicalRows -Rows $Rows
    $ResolvedPath = ''
    $FileHash = ''
    $Valid = $true
    if ([string]::IsNullOrWhiteSpace($Path) -or -not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        $Errors.Add('summary CSV input is missing')
        $Valid = $false
    }
    else {
        $ResolvedPath = [System.IO.Path]::GetFullPath($Path)
        $SummaryText = $null
        if ([string]::IsNullOrWhiteSpace($SafeRoot)) {
            $ResolvedPath = (Resolve-Path -LiteralPath $Path).Path
            $FileHash = Get-PilotAcceptanceFileHash -Path $ResolvedPath
            try {
                $SummaryText = Get-Content -Raw -Encoding UTF8 -LiteralPath $ResolvedPath -ErrorAction Stop
            }
            catch {
                $Errors.Add('summary CSV input cannot be parsed')
                $Valid = $false
            }
        }
        else {
            $LockedSnapshot = Get-PilotLockedUtf8Snapshot -Root $SafeRoot -Path $ResolvedPath -MaxBytes $script:PilotMaxRolloutBytes
            if ($null -ne $LockedSnapshot) {
                $FileHash = $LockedSnapshot.sha256
                $SummaryText = $LockedSnapshot.text
            }
        }
        if (-not (Test-PilotAcceptanceSha256 -Value $FileHash)) {
            $Errors.Add('summary CSV input hash is unavailable')
            $Valid = $false
        }
        if ($null -eq $SummaryText) {
            $Errors.Add('summary CSV input cannot be parsed')
            $Valid = $false
        }
        else {
            try {
                $SummaryRows = @($SummaryText | ConvertFrom-Csv -ErrorAction Stop)
                $SummaryCanonical = Get-PilotAcceptanceCanonicalRows -Rows $SummaryRows
                if ($SummaryCanonical -cne $CanonicalRows) {
                    $Errors.Add('summary CSV input does not match supplied rows')
                    $Valid = $false
                }
            }
            catch {
                $Errors.Add('summary CSV input cannot be parsed')
                $Valid = $false
            }
        }
    }
    return [pscustomobject]@{
        valid = $Valid
        path = $ResolvedPath
        sha256 = $FileHash
        commit_sha = $CommitSha
        row_count = $Rows.Count
        canonical_rows = $CanonicalRows
        canonical_sha256 = Get-PilotAcceptanceHash -Text $CanonicalRows
    }
}

function Get-PilotAcceptanceCanonicalRows {
    param([AllowEmptyCollection()][object[]]$Rows = @())
    $Lines = [System.Collections.Generic.List[string]]::new()
    foreach ($Row in $Rows) {
        $Values = [System.Collections.Generic.List[string]]::new()
        foreach ($Field in $script:PilotAcceptanceRequiredFields) {
            $Raw = Get-PilotAcceptanceProperty -Value $Row -Name $Field
            $Encoded = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes([string]$Raw))
            $Values.Add($Encoded)
        }
        $Lines.Add(($Values -join '|'))
    }
    return (@($Lines | Sort-Object) -join "`n")
}

function Get-PilotAcceptanceMedian {
    param([Parameter(Mandatory = $true)][AllowEmptyCollection()][double[]]$Values)
    if ($Values.Count -eq 0) {
        return $null
    }
    [array]::Sort($Values)
    $Middle = [int][math]::Floor($Values.Count / 2)
    if (($Values.Count % 2) -eq 1) {
        return $Values[$Middle]
    }
    return ($Values[$Middle - 1] + $Values[$Middle]) / 2.0
}

function Test-PilotAcceptanceCases {
    param(
        [AllowEmptyCollection()][int[]]$Actual = @(),
        [AllowEmptyCollection()][int[]]$Expected = @()
    )
    if ($Actual.Count -ne $Expected.Count -or @($Actual | Select-Object -Unique).Count -ne $Actual.Count) {
        return $false
    }
    return (@($Actual | Sort-Object) -join ',') -ceq (@($Expected | Sort-Object) -join ',')
}

function Get-PilotAcceptanceDelegation {
    param(
        [AllowEmptyCollection()][object[]]$Rows = @(),
        [AllowEmptyString()][string]$SafeRoot = '',
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][System.Collections.Generic.List[string]]$Errors
    )
    $Eligible = 0
    $Delegated = 0
    foreach ($Row in $Rows) {
        $Path = [string](Get-PilotAcceptanceProperty -Value $Row.raw -Name 'telemetry')
        $TelemetryText = $null
        if (-not [string]::IsNullOrWhiteSpace($Path)) {
            if ([string]::IsNullOrWhiteSpace($SafeRoot)) {
                try { $TelemetryText = Get-Content -Raw -Encoding UTF8 -LiteralPath $Path -ErrorAction Stop } catch { }
            }
            else {
                $TelemetryText = Get-PilotLockedUtf8Text -Root $SafeRoot -Path $Path -MaxBytes $script:PilotMaxRolloutBytes
            }
        }
        if ($null -eq $TelemetryText) {
            $Errors.Add("orchestrated telemetry is missing for case $($Row.case)")
            continue
        }
        $LineNumber = 0
        foreach ($Line in ($TelemetryText -split "`r?`n")) {
            $LineNumber++
            if ([string]::IsNullOrWhiteSpace($Line)) {
                continue
            }
            try {
                $Dispatch = $Line | ConvertFrom-Json -ErrorAction Stop
            }
            catch {
                $Errors.Add("orchestrated telemetry is not JSON for case $($Row.case), line $LineNumber")
                continue
            }
            $Model = Get-PilotAcceptanceProperty -Value $Dispatch -Name 'model'
            if ($Model -isnot [string] -or [string]::IsNullOrWhiteSpace($Model)) {
                $Errors.Add("orchestrated telemetry model is invalid for case $($Row.case), line $LineNumber")
                continue
            }
            $Eligible++
            if ($Model -cmatch '^gpt-5\.6-(terra|luna)$') {
                $Delegated++
            }
        }
    }
    $Percentage = if ($Eligible -eq 0) { $null } else { 100.0 * $Delegated / $Eligible }
    return [pscustomobject]@{
        numerator = $Delegated
        denominator = $Eligible
        percentage = $Percentage
    }
}

function Resolve-PilotSmokeArtifactPaths {
    param(
        [Parameter(Mandatory = $true)][string]$PilotResultsRoot,
        [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')][string]$SmokeRunId
    )

    $RootPath = [System.IO.Path]::GetFullPath($PilotResultsRoot)
    if (-not (Test-Path -LiteralPath $RootPath -PathType Container)) {
        throw 'controller-owned pilot results root is missing or unsafe.'
    }
    $RootItem = Get-Item -Force -LiteralPath $RootPath -ErrorAction Stop
    if (($RootItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw 'controller-owned pilot results root is missing or unsafe.'
    }
    $RunDirectory = [System.IO.Path]::GetFullPath((Join-Path $RootPath $SmokeRunId))
    $Prefix = $RootPath.TrimEnd([System.IO.Path]::DirectorySeparatorChar, [System.IO.Path]::AltDirectorySeparatorChar) +
        [System.IO.Path]::DirectorySeparatorChar
    if (-not $RunDirectory.StartsWith($Prefix, [System.StringComparison]::OrdinalIgnoreCase) -or
        -not (Test-Path -LiteralPath $RunDirectory -PathType Container)) {
        throw 'controller-owned smoke run directory is missing or unsafe.'
    }
    $RunItem = Get-Item -Force -LiteralPath $RunDirectory -ErrorAction Stop
    if (($RunItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw 'controller-owned smoke run directory is missing or unsafe.'
    }
    $AcceptancePath = Join-Path $RunDirectory 'acceptance.json'
    $SummaryPath = Join-Path $RunDirectory 'summary.csv'
    foreach ($Path in @($AcceptancePath, $SummaryPath)) {
        if (-not (Test-PilotReparseSafePath -Root $RootPath -Path $Path)) {
            throw 'controller-owned smoke artifacts are missing, external, or unsafe.'
        }
    }
    return [pscustomobject]@{
        root = $RootPath
        run = $RunDirectory
        acceptance = [System.IO.Path]::GetFullPath($AcceptancePath)
        summary = [System.IO.Path]::GetFullPath($SummaryPath)
    }
}

function Test-PilotSmokeTelemetryInputs {
    param(
        [Parameter(Mandatory = $true)][object[]]$Rows,
        [Parameter(Mandatory = $true)][string]$RunRoot,
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][System.Collections.Generic.List[string]]$Errors
    )

    $Valid = $true
    foreach ($Row in $Rows) {
        if ((Get-PilotAcceptanceProperty -Value $Row -Name 'mode') -cne 'orchestrated') {
            continue
        }
        $TelemetryPath = Get-PilotAcceptanceProperty -Value $Row -Name 'telemetry'
        if ($TelemetryPath -isnot [string] -or [string]::IsNullOrWhiteSpace($TelemetryPath) -or
            -not (Test-PilotReparseSafePath -Root $RunRoot -Path $TelemetryPath)) {
            $Errors.Add('smoke acceptance telemetry path is external or unsafe')
            $Valid = $false
            continue
        }
        $TelemetryText = Get-PilotLockedUtf8Text -Root $RunRoot -Path $TelemetryPath -MaxBytes $script:PilotMaxRolloutBytes
        if ($null -eq $TelemetryText) {
            $Errors.Add('smoke acceptance telemetry cannot be read safely')
            $Valid = $false
            continue
        }
        foreach ($Line in ($TelemetryText -split "`r?`n")) {
            if ([string]::IsNullOrWhiteSpace($Line)) { continue }
            try { $Line | ConvertFrom-Json -ErrorAction Stop | Out-Null }
            catch {
                $Errors.Add('smoke acceptance telemetry is not valid JSON')
                $Valid = $false
                break
            }
        }
    }
    return $Valid
}

function Test-PilotSmokeArtifact {
    param(
        [Parameter(Mandatory = $true)][string]$PilotResultsRoot,
        [Parameter(Mandatory = $true)][AllowEmptyString()][string]$SmokeRunId,
        [Parameter(Mandatory = $true)][string]$CommitSha,
        [Parameter(Mandatory = $true)][string]$ProfileRoot,
        [AllowNull()][object]$ResolvedPilotRoleProfile = $null,
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][System.Collections.Generic.List[string]]$Errors
    )
    if (-not (Test-PilotAcceptanceSha -Value $CommitSha)) {
        $Errors.Add('current commit SHA is invalid')
        return $false
    }
    if ([string]::IsNullOrWhiteSpace($SmokeRunId) -or $SmokeRunId -cnotmatch '^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$') {
        $Errors.Add('full gate requires a smoke acceptance artifact')
        return $false
    }
    try {
        $ArtifactPaths = Resolve-PilotSmokeArtifactPaths `
            -PilotResultsRoot $PilotResultsRoot `
            -SmokeRunId $SmokeRunId
        $ArtifactJson = Get-PilotLockedUtf8Text `
            -Root $ArtifactPaths.run `
            -Path $ArtifactPaths.acceptance `
            -MaxBytes 1048576
        if ($null -eq $ArtifactJson) { throw 'unsafe smoke acceptance artifact' }
        $Artifact = $ArtifactJson | ConvertFrom-Json -ErrorAction Stop
    }
    catch {
        $Errors.Add('smoke acceptance artifact is not valid JSON')
        return $false
    }
    if ($Artifact -isnot [pscustomobject]) {
        $Errors.Add('smoke acceptance artifact is not an object')
        return $false
    }
    $ProfileEvidence = Get-PilotAcceptanceRoleProfileEvidence `
        -ProfileRoot $ProfileRoot `
        -ResolvedPilotRoleProfile $ResolvedPilotRoleProfile
    if (-not $ProfileEvidence.valid) {
        $Errors.Add('smoke acceptance expected pilot role profile is invalid')
        return $false
    }
    $Valid = $true
    $RootFields = @(
        'schema_version', 'status', 'stage', 'gate', 'commit_sha', 'matrix', 'source_dirty',
        'role_profiles', 'input_summary', 'smoke_prerequisite', 'metrics', 'errors'
    )
    if (-not (Test-PilotAcceptancePropertySet -Value $Artifact -Expected $RootFields)) {
        $Errors.Add('smoke acceptance artifact fields are invalid')
        return $false
    }
    if (-not (Test-PilotAcceptanceIntegerValue -Value (Get-PilotAcceptanceProperty -Value $Artifact -Name 'schema_version')) -or
        (Get-PilotAcceptanceInteger -Value (Get-PilotAcceptanceProperty -Value $Artifact -Name 'schema_version')) -ne $script:PilotAcceptanceSchemaVersion) {
        $Errors.Add('smoke acceptance schema version is invalid')
        $Valid = $false
    }
    $ArtifactCommit = Get-PilotAcceptanceProperty -Value $Artifact -Name 'commit_sha'
    if ((Get-PilotAcceptanceProperty -Value $Artifact -Name 'status') -isnot [string] -or
        (Get-PilotAcceptanceProperty -Value $Artifact -Name 'status') -cne 'passed' -or
        (Get-PilotAcceptanceProperty -Value $Artifact -Name 'stage') -isnot [string] -or
        (Get-PilotAcceptanceProperty -Value $Artifact -Name 'stage') -cne 'post-dispatch' -or
        (Get-PilotAcceptanceProperty -Value $Artifact -Name 'gate') -isnot [string] -or
        (Get-PilotAcceptanceProperty -Value $Artifact -Name 'gate') -cne 'smoke' -or
        -not (Test-PilotAcceptanceSha -Value $ArtifactCommit) -or $ArtifactCommit -cne $CommitSha) {
        $Errors.Add('smoke acceptance status, stage, gate, or commit is invalid')
        $Valid = $false
    }
    $Matrix = Get-PilotAcceptanceProperty -Value $Artifact -Name 'matrix'
    if (-not (Test-PilotAcceptancePropertySet -Value $Matrix -Expected @('mode', 'cases', 'expected_rows', 'actual_rows')) -or
        (Get-PilotAcceptanceProperty -Value $Matrix -Name 'mode') -cne 'all' -or
        -not (Test-PilotAcceptanceCases -Actual @((Get-PilotAcceptanceProperty -Value $Matrix -Name 'cases')) -Expected $script:PilotAcceptanceSmokeCases) -or
        -not (Test-PilotAcceptanceIntegerValue -Value (Get-PilotAcceptanceProperty -Value $Matrix -Name 'expected_rows')) -or
        -not (Test-PilotAcceptanceIntegerValue -Value (Get-PilotAcceptanceProperty -Value $Matrix -Name 'actual_rows')) -or
        (Get-PilotAcceptanceInteger -Value (Get-PilotAcceptanceProperty -Value $Matrix -Name 'expected_rows')) -ne 6 -or
        (Get-PilotAcceptanceInteger -Value (Get-PilotAcceptanceProperty -Value $Matrix -Name 'actual_rows')) -ne 6) {
        $Errors.Add('smoke acceptance matrix is invalid')
        $Valid = $false
    }
    $SourceDirty = Get-PilotAcceptanceProperty -Value $Artifact -Name 'source_dirty'
    if (-not (Test-PilotAcceptancePropertySet -Value $SourceDirty -Expected @('before', 'after')) -or
        (Get-PilotAcceptanceProperty -Value $SourceDirty -Name 'before') -isnot [bool] -or
        (Get-PilotAcceptanceProperty -Value $SourceDirty -Name 'after') -isnot [bool] -or
        (Get-PilotAcceptanceProperty -Value $SourceDirty -Name 'before') -ne $false -or
        (Get-PilotAcceptanceProperty -Value $SourceDirty -Name 'after') -ne $false) {
        $Errors.Add('smoke acceptance source cleanliness is invalid')
        $Valid = $false
    }
    if (-not (Test-PilotAcceptanceRoleProfilesArtifact `
            -Value (Get-PilotAcceptanceProperty -Value $Artifact -Name 'role_profiles') `
            -ProfileEvidence $ProfileEvidence)) {
        $Errors.Add('smoke acceptance role profile evidence is invalid')
        $Valid = $false
    }
    $Input = Get-PilotAcceptanceProperty -Value $Artifact -Name 'input_summary'
    $InputFields = @('path', 'sha256', 'commit_sha', 'row_count', 'canonical_rows', 'canonical_sha256')
    if (-not (Test-PilotAcceptancePropertySet -Value $Input -Expected $InputFields)) {
        $Errors.Add('smoke acceptance input summary is invalid')
        return $false
    }
    $Canonical = Get-PilotAcceptanceProperty -Value $Input -Name 'canonical_rows'
    $CanonicalHash = Get-PilotAcceptanceProperty -Value $Input -Name 'canonical_sha256'
    $SummaryPath = Get-PilotAcceptanceProperty -Value $Input -Name 'path'
    $SummaryHash = Get-PilotAcceptanceProperty -Value $Input -Name 'sha256'
    $InputCommit = Get-PilotAcceptanceProperty -Value $Input -Name 'commit_sha'
    $RowCount = Get-PilotAcceptanceInteger -Value (Get-PilotAcceptanceProperty -Value $Input -Name 'row_count')
    $LockedSummarySnapshot = if ($SummaryPath -is [string]) {
        Get-PilotLockedUtf8Snapshot -Root $ArtifactPaths.run -Path $SummaryPath -MaxBytes $script:PilotMaxRolloutBytes
    }
    else {
        $null
    }
    if ($Canonical -isnot [string] -or -not (Test-PilotAcceptanceSha256 -Value $CanonicalHash) -or
        (Get-PilotAcceptanceHash -Text $Canonical) -cne $CanonicalHash -or
        $SummaryPath -isnot [string] -or $SummaryPath -cne $ArtifactPaths.summary -or
        -not (Test-PilotAcceptanceSha256 -Value $SummaryHash) -or
        $null -eq $LockedSummarySnapshot -or $LockedSummarySnapshot.sha256 -cne $SummaryHash -or
        -not (Test-PilotAcceptanceSha -Value $InputCommit) -or $InputCommit -cne $CommitSha -or
        -not (Test-PilotAcceptanceIntegerValue -Value (Get-PilotAcceptanceProperty -Value $Input -Name 'row_count')) -or $RowCount -ne 6) {
        $Errors.Add('smoke acceptance input summary path, hash, or commit is invalid')
        $Valid = $false
    }
    else {
        try {
            $SummaryText = $LockedSummarySnapshot.text
            if ($null -eq $SummaryText) { throw 'unsafe smoke summary CSV' }
            $SummaryRows = @($SummaryText | ConvertFrom-Csv -ErrorAction Stop)
            if ((Get-PilotAcceptanceCanonicalRows -Rows $SummaryRows) -cne $Canonical) {
                $Errors.Add('smoke acceptance canonical rows do not match summary CSV')
                $Valid = $false
            }
            if (-not (Test-PilotSmokeTelemetryInputs -Rows $SummaryRows -RunRoot $ArtifactPaths.run -Errors $Errors)) {
                $Valid = $false
            }
        }
        catch {
            $Errors.Add('smoke acceptance summary CSV cannot be parsed')
            $Valid = $false
        }
    }
    $SmokePrerequisite = Get-PilotAcceptanceProperty -Value $Artifact -Name 'smoke_prerequisite'
    if (-not (Test-PilotAcceptancePropertySet -Value $SmokePrerequisite -Expected @('required', 'passed', 'run_id')) -or
        (Get-PilotAcceptanceProperty -Value $SmokePrerequisite -Name 'required') -isnot [bool] -or
        (Get-PilotAcceptanceProperty -Value $SmokePrerequisite -Name 'required') -ne $false -or
        (Get-PilotAcceptanceProperty -Value $SmokePrerequisite -Name 'passed') -isnot [bool] -or
        (Get-PilotAcceptanceProperty -Value $SmokePrerequisite -Name 'passed') -ne $true -or
        (Get-PilotAcceptanceProperty -Value $SmokePrerequisite -Name 'run_id') -isnot [string]) {
        $Errors.Add('smoke acceptance prerequisite fields are invalid')
        $Valid = $false
    }
    $Metrics = Get-PilotAcceptanceProperty -Value $Artifact -Name 'metrics'
    $MetricNames = @('matrix', 'row_completeness', 'success_parity', 'delegation', 'median_latency', 'recovery', 'source_cleanliness', 'clone_safety', 'manifest_safety', 'role_profiles', 'summary_input')
    $MetricFields = @{
        matrix = @('passed', 'numerator', 'denominator')
        row_completeness = @('passed', 'numerator', 'denominator')
        success_parity = @('passed', 'baseline_numerator', 'baseline_denominator', 'orchestrated_numerator', 'orchestrated_denominator')
        delegation = @('passed', 'numerator', 'denominator', 'percentage', 'threshold_percent')
        median_latency = @('passed', 'baseline_seconds', 'orchestrated_seconds', 'overhead_percent', 'threshold_percent')
        recovery = @('passed', 'total', 'per_route_maximum', 'aggregate_maximum')
        source_cleanliness = @('passed', 'dirty_before', 'dirty_after')
        clone_safety = @('passed', 'observable_only')
        manifest_safety = @('passed', 'observable_only')
        role_profiles = @('passed', 'observable_only')
        summary_input = @('passed', 'row_count', 'sha256')
    }
    if (-not (Test-PilotAcceptancePropertySet -Value $Metrics -Expected $MetricNames)) {
        $Errors.Add('smoke acceptance metrics fields are invalid')
        $Valid = $false
    }
    foreach ($Name in $MetricNames) {
        $Metric = Get-PilotAcceptanceProperty -Value $Metrics -Name $Name
        if (-not (Test-PilotAcceptancePropertySet -Value $Metric -Expected $MetricFields[$Name]) -or
            (Get-PilotAcceptanceProperty -Value $Metric -Name 'passed') -isnot [bool] -or
            (Get-PilotAcceptanceProperty -Value $Metric -Name 'passed') -ne $true) {
            $Errors.Add("smoke acceptance metric $Name is invalid")
            $Valid = $false
        }
    }
    foreach ($Name in @('matrix', 'row_completeness')) {
        $Metric = Get-PilotAcceptanceProperty -Value $Metrics -Name $Name
        if (-not (Test-PilotAcceptanceIntegerValue -Value (Get-PilotAcceptanceProperty -Value $Metric -Name 'numerator')) -or
            -not (Test-PilotAcceptanceIntegerValue -Value (Get-PilotAcceptanceProperty -Value $Metric -Name 'denominator'))) {
            $Errors.Add("smoke acceptance metric $Name counts are invalid")
            $Valid = $false
        }
    }
    foreach ($Name in @('baseline_numerator', 'baseline_denominator', 'orchestrated_numerator', 'orchestrated_denominator')) {
        if (-not (Test-PilotAcceptanceIntegerValue -Value (Get-PilotAcceptanceProperty -Value (Get-PilotAcceptanceProperty -Value $Metrics -Name 'success_parity') -Name $Name))) {
            $Errors.Add('smoke acceptance success parity counts are invalid')
            $Valid = $false
        }
    }
    foreach ($Name in @('numerator', 'denominator')) {
        if (-not (Test-PilotAcceptanceIntegerValue -Value (Get-PilotAcceptanceProperty -Value (Get-PilotAcceptanceProperty -Value $Metrics -Name 'delegation') -Name $Name))) {
            $Errors.Add('smoke acceptance delegation counts are invalid')
            $Valid = $false
        }
    }
    foreach ($Name in @('percentage', 'threshold_percent')) {
        if (-not (Test-PilotAcceptanceNumber -Value (Get-PilotAcceptanceProperty -Value (Get-PilotAcceptanceProperty -Value $Metrics -Name 'delegation') -Name $Name))) {
            $Errors.Add('smoke acceptance delegation numbers are invalid')
            $Valid = $false
        }
    }
    foreach ($Name in @('baseline_seconds', 'orchestrated_seconds', 'overhead_percent', 'threshold_percent')) {
        if (-not (Test-PilotAcceptanceNumber -Value (Get-PilotAcceptanceProperty -Value (Get-PilotAcceptanceProperty -Value $Metrics -Name 'median_latency') -Name $Name))) {
            $Errors.Add('smoke acceptance latency numbers are invalid')
            $Valid = $false
        }
    }
    foreach ($Name in @('total', 'per_route_maximum', 'aggregate_maximum')) {
        if (-not (Test-PilotAcceptanceIntegerValue -Value (Get-PilotAcceptanceProperty -Value (Get-PilotAcceptanceProperty -Value $Metrics -Name 'recovery') -Name $Name))) {
            $Errors.Add('smoke acceptance recovery counts are invalid')
            $Valid = $false
        }
    }
    foreach ($Name in @('source_cleanliness', 'clone_safety', 'manifest_safety', 'role_profiles')) {
        $Metric = Get-PilotAcceptanceProperty -Value $Metrics -Name $Name
        $Fields = @($Metric.PSObject.Properties | Where-Object { $_.Name -ne 'passed' })
        if (@($Fields | Where-Object { $_.Value -isnot [bool] }).Count -ne 0) {
            $Errors.Add("smoke acceptance metric $Name boolean fields are invalid")
            $Valid = $false
        }
    }
    $SummaryMetric = Get-PilotAcceptanceProperty -Value $Metrics -Name 'summary_input'
    if (-not (Test-PilotAcceptanceIntegerValue -Value (Get-PilotAcceptanceProperty -Value $SummaryMetric -Name 'row_count')) -or
        -not (Test-PilotAcceptanceSha256 -Value (Get-PilotAcceptanceProperty -Value $SummaryMetric -Name 'sha256'))) {
        $Errors.Add('smoke acceptance summary input metric is invalid')
        $Valid = $false
    }
    if ($Valid) {
        $Recomputed = Invoke-PilotAcceptance `
            -Rows $SummaryRows `
            -Gate 'smoke' `
            -Mode 'all' `
            -Cases $script:PilotAcceptanceSmokeCases `
            -Stage 'post-dispatch' `
            -CommitSha $CommitSha `
            -SummaryPath $SummaryPath `
            -SourceDirtyBefore $false `
            -SourceDirtyAfter $false `
            -CloneSafetyOk $true `
            -ManifestSafetyOk $true `
            -ProfileRoot $ProfileRoot `
            -PilotResultsRoot $ArtifactPaths.run `
            -ResolvedPilotRoleProfile $ResolvedPilotRoleProfile
        if ($Recomputed.status -cne 'passed' -or
            ($Recomputed.metrics | ConvertTo-Json -Depth 8 -Compress) -cne ($Metrics | ConvertTo-Json -Depth 8 -Compress) -or
            -not (Test-PilotAcceptanceRoleProfilesArtifact `
                -Value $Recomputed.role_profiles `
                -ProfileEvidence $ProfileEvidence)) {
            $Errors.Add('smoke acceptance metrics do not match the trusted summary input')
            $Valid = $false
        }
    }
    if ($ArtifactJson -notmatch '(?s),\s*"errors"\s*:\s*\[\s*\]\s*}\s*$') {
        $Errors.Add('smoke acceptance errors field is invalid')
        $Valid = $false
    }
    return $Valid
}

function Invoke-PilotAcceptance {
    [OutputType([pscustomobject])]
    param(
        [AllowEmptyCollection()][object[]]$Rows = @(),
        [ValidateSet('none', 'smoke', 'full')][string]$Gate = 'none',
        [ValidateSet('baseline', 'orchestrated', 'all')][string]$Mode = 'all',
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][int[]]$Cases,
        [ValidateSet('pre-dispatch', 'post-dispatch')][string]$Stage = 'post-dispatch',
        [Parameter(Mandatory = $true)][string]$CommitSha,
        [Parameter(Mandatory = $true)][AllowEmptyString()][string]$SummaryPath,
        [bool]$SourceDirtyBefore = $false,
        [bool]$SourceDirtyAfter = $false,
        [bool]$CloneSafetyOk = $false,
        [bool]$ManifestSafetyOk = $false,
        [Parameter(Mandatory = $true)][string]$ProfileRoot,
        [Parameter(Mandatory = $true)][string]$PilotResultsRoot,
        [AllowEmptyString()][string]$SmokeRunId = '',
        [AllowNull()][object]$ResolvedPilotRoleProfile = $null,
        [AllowEmptyCollection()][string[]]$AdditionalErrors = @()
    )
    $Errors = [System.Collections.Generic.List[string]]::new()
    foreach ($AdditionalError in $AdditionalErrors) {
        if (-not [string]::IsNullOrWhiteSpace($AdditionalError)) {
            $Errors.Add($AdditionalError)
        }
    }
    $ProfileEvidence = Get-PilotAcceptanceRoleProfileEvidence `
        -ProfileRoot $ProfileRoot `
        -ResolvedPilotRoleProfile $ResolvedPilotRoleProfile
    if (-not $ProfileEvidence.valid) {
        $Errors.Add('resolved pilot role profile evidence is missing or invalid')
    }
    $CanonicalRows = Get-PilotAcceptanceCanonicalRows -Rows $Rows
    $SummaryInput = Get-PilotAcceptanceSummaryInput `
        -Rows $Rows `
        -Path $SummaryPath `
        -CommitSha $CommitSha `
        -SafeRoot $(if ($Gate -in @('smoke', 'full')) { $PilotResultsRoot } else { '' }) `
        -Errors $Errors
    $StagePassed = $Stage -ceq 'post-dispatch'
    if (-not $StagePassed) {
        $Errors.Add('acceptance artifact must be calculated post-dispatch')
    }
    $CommitPassed = Test-PilotAcceptanceSha -Value $CommitSha
    if (-not $CommitPassed) {
        $Errors.Add('current commit SHA is invalid')
    }
    $ExpectedCases = @($Cases)
    if ($Gate -eq 'smoke') {
        $ExpectedCases = $script:PilotAcceptanceSmokeCases
    }
    elseif ($Gate -eq 'full') {
        $ExpectedCases = $script:PilotAcceptanceFullCases
    }
    $MatrixValid = $true
    if ($Gate -in @('smoke', 'full') -and $Mode -cne 'all') {
        $Errors.Add("$Gate gate requires mode all")
        $MatrixValid = $false
    }
    if (-not (Test-PilotAcceptanceCases -Actual $Cases -Expected $ExpectedCases)) {
        $Errors.Add("$Gate gate has an invalid case matrix")
        $MatrixValid = $false
    }
    $ExpectedModes = if ($Mode -eq 'all') { @('baseline', 'orchestrated') } else { @($Mode) }
    $ExpectedKeys = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::Ordinal)
    foreach ($CurrentMode in $ExpectedModes) {
        foreach ($Case in $ExpectedCases) {
            [void]$ExpectedKeys.Add("$CurrentMode|$Case")
        }
    }
    $Records = [System.Collections.Generic.List[object]]::new()
    $ObservedKeys = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::Ordinal)
    $RowsValid = $true
    foreach ($Row in $Rows) {
        $ModeValue = Get-PilotAcceptanceProperty -Value $Row -Name 'mode'
        $CaseValue = Get-PilotAcceptanceCaseNumber -Value (Get-PilotAcceptanceProperty -Value $Row -Name 'case')
        $RowValid = $true
        if ($ModeValue -isnot [string] -or $ModeValue -cnotin $ExpectedModes -or $null -eq $CaseValue) {
            $Errors.Add('summary row has an invalid mode or case')
            $RowValid = $false
        }
        $Key = if ($RowValid) { "$ModeValue|$CaseValue" } else { '' }
        if ($RowValid -and -not $ExpectedKeys.Contains($Key)) {
            $Errors.Add("summary row $Key is outside the requested matrix")
            $RowValid = $false
        }
        elseif ($RowValid -and -not $ObservedKeys.Add($Key)) {
            $Errors.Add("summary row $Key is duplicated")
            $RowValid = $false
        }
        $ExitCode = Get-PilotAcceptanceInteger -Value (Get-PilotAcceptanceProperty -Value $Row -Name 'exit_code')
        $Duration = Get-PilotAcceptanceDuration -Value (Get-PilotAcceptanceProperty -Value $Row -Name 'elapsed_seconds')
        $Recovery = Get-PilotAcceptanceInteger -Value (Get-PilotAcceptanceProperty -Value $Row -Name 'recovery_count')
        $Checks = @('event_validation_ok', 'final_validation_ok', 'telemetry_validation_ok', 'case_validation_ok') |
            ForEach-Object { ConvertTo-PilotAcceptanceBoolean -Value (Get-PilotAcceptanceProperty -Value $Row -Name $_) }
        if ($null -eq $ExitCode -or $null -eq $Duration -or $null -eq $Recovery -or $Recovery -notin @(0, 1) -or $Checks -contains $null) {
            $Errors.Add("summary row $Key has invalid success inputs")
            $RowValid = $false
        }
        if ($ModeValue -ceq 'baseline' -and $Recovery -ne 0) {
            $Errors.Add("baseline summary row $Key has recovery")
            $RowValid = $false
        }
        if (-not $ProfileEvidence.valid -or -not (Test-PilotAcceptanceProfileRowEvidence `
                -Row $Row `
                -Mode $ModeValue `
                -ProfileEvidence $ProfileEvidence)) {
            $Errors.Add("summary row $Key has invalid pilot role profile evidence")
            $RowValid = $false
        }
        $RowSuccess = $RowValid -and $ExitCode -eq 0 -and -not ($Checks -contains $false)
        $Records.Add([pscustomobject]@{
            raw = $Row; mode = $ModeValue; case = $CaseValue; key = $Key; valid = $RowValid
            success = $RowSuccess; duration = $Duration; recovery = $Recovery
        })
        if (-not $RowValid) {
            $RowsValid = $false
        }
    }
    if ($ObservedKeys.Count -ne $ExpectedKeys.Count) {
        $Errors.Add('summary rows are incomplete')
        $RowsValid = $false
    }
    foreach ($ExpectedKey in $ExpectedKeys) {
        if (-not $ObservedKeys.Contains($ExpectedKey)) {
            $Errors.Add("summary row $ExpectedKey is missing")
            $RowsValid = $false
        }
    }
    $Baseline = @($Records | Where-Object { $_.mode -ceq 'baseline' })
    $Orchestrated = @($Records | Where-Object { $_.mode -ceq 'orchestrated' })
    $BaselineSuccess = @($Baseline | Where-Object { $_.success }).Count
    $OrchestratedSuccess = @($Orchestrated | Where-Object { $_.success }).Count
    $SuccessParity = $RowsValid -and $Baseline.Count -gt 0 -and $Orchestrated.Count -gt 0 -and
        $OrchestratedSuccess / $Orchestrated.Count -ge $BaselineSuccess / $Baseline.Count
    if (-not $SuccessParity) {
        $Errors.Add('orchestrated success rate is lower than baseline or incomplete')
    }
    $BaselineDurations = [double[]]@($Baseline | ForEach-Object { $_.duration } | Where-Object { $null -ne $_ })
    $OrchestratedDurations = [double[]]@($Orchestrated | ForEach-Object { $_.duration } | Where-Object { $null -ne $_ })
    $BaselineMedian = Get-PilotAcceptanceMedian -Values $BaselineDurations
    $OrchestratedMedian = Get-PilotAcceptanceMedian -Values $OrchestratedDurations
    $Overhead = if ($null -eq $BaselineMedian -or $BaselineMedian -le 0 -or $null -eq $OrchestratedMedian) { $null } else { 100.0 * ($OrchestratedMedian / $BaselineMedian - 1.0) }
    $LatencyPassed = $RowsValid -and $null -ne $Overhead -and $Overhead -le 25.0
    if (-not $LatencyPassed) {
        $Errors.Add('median latency is invalid or more than 25 percent above baseline')
    }
    $Delegation = Get-PilotAcceptanceDelegation `
        -Rows $Orchestrated `
        -SafeRoot $(if ($Gate -in @('smoke', 'full')) { $PilotResultsRoot } else { '' }) `
        -Errors $Errors
    $DelegationPassed = $RowsValid -and $null -ne $Delegation.percentage -and $Delegation.percentage -ge 70.0
    if (-not $DelegationPassed) {
        $Errors.Add('Terra/Luna delegation is below 70 percent or invalid')
    }
    $RecoveryTotal = @($Orchestrated | ForEach-Object { $_.recovery } | Where-Object { $null -ne $_ } | Measure-Object -Sum).Sum
    $RecoveryPassed = $RowsValid -and $RecoveryTotal -le 1
    if (-not $RecoveryPassed) {
        $Errors.Add('recovery count exceeds the aggregate limit')
    }
    $SourcePassed = -not $SourceDirtyBefore -and -not $SourceDirtyAfter
    if (-not $SourcePassed) {
        $Errors.Add('source worktree is dirty before or after evaluation')
    }
    if (-not $CloneSafetyOk) {
        $Errors.Add('observable clone safety evidence is missing')
    }
    if (-not $ManifestSafetyOk) {
        $Errors.Add('observable manifest safety evidence is missing')
    }
    $SmokeErrors = [System.Collections.Generic.List[string]]::new()
    $SmokePassed = if ($Gate -eq 'full') {
        Test-PilotSmokeArtifact `
            -PilotResultsRoot $PilotResultsRoot `
            -SmokeRunId $SmokeRunId `
            -CommitSha $CommitSha `
            -ProfileRoot $ProfileRoot `
            -ResolvedPilotRoleProfile $ResolvedPilotRoleProfile `
            -Errors $SmokeErrors
    }
    else {
        $true
    }
    foreach ($SmokeError in $SmokeErrors) {
        $Errors.Add($SmokeError)
    }
    $StatusPassed = $MatrixValid -and $RowsValid -and $SuccessParity -and $LatencyPassed -and $DelegationPassed -and
        $RecoveryPassed -and $SourcePassed -and $CloneSafetyOk -and $ManifestSafetyOk -and $SmokePassed -and
        $StagePassed -and $CommitPassed -and $SummaryInput.valid -and $ProfileEvidence.valid -and $Errors.Count -eq 0
    return [pscustomobject]@{
        schema_version = $script:PilotAcceptanceSchemaVersion
        status = if ($StatusPassed) { 'passed' } else { 'failed' }
        stage = $Stage
        gate = $Gate
        commit_sha = $CommitSha
        matrix = [pscustomobject]@{
            mode = $Mode; cases = @($ExpectedCases); expected_rows = $ExpectedKeys.Count; actual_rows = $Rows.Count
        }
        source_dirty = [pscustomobject]@{ before = $SourceDirtyBefore; after = $SourceDirtyAfter }
        role_profiles = [pscustomobject]@{
            baseline = $script:PilotAcceptanceBaselineTuple
            orchestrated = [pscustomobject]@{
                name = $ProfileEvidence.name
                sha256 = $ProfileEvidence.sha256
                tuples = @($ProfileEvidence.tuples)
            }
        }
        input_summary = [pscustomobject]@{
            path = $SummaryInput.path
            sha256 = $SummaryInput.sha256
            commit_sha = $SummaryInput.commit_sha
            row_count = $SummaryInput.row_count
            canonical_rows = $SummaryInput.canonical_rows
            canonical_sha256 = $SummaryInput.canonical_sha256
        }
        smoke_prerequisite = [pscustomobject]@{
            required = $Gate -eq 'full'; passed = $SmokePassed; run_id = $SmokeRunId
        }
        metrics = [pscustomobject]@{
            matrix = [pscustomobject]@{ passed = $MatrixValid; numerator = $Rows.Count; denominator = $ExpectedKeys.Count }
            row_completeness = [pscustomobject]@{ passed = $RowsValid; numerator = $ObservedKeys.Count; denominator = $ExpectedKeys.Count }
            success_parity = [pscustomobject]@{
                passed = $SuccessParity; baseline_numerator = $BaselineSuccess; baseline_denominator = $Baseline.Count
                orchestrated_numerator = $OrchestratedSuccess; orchestrated_denominator = $Orchestrated.Count
            }
            delegation = [pscustomobject]@{
                passed = $DelegationPassed; numerator = $Delegation.numerator; denominator = $Delegation.denominator
                percentage = $Delegation.percentage; threshold_percent = 70.0
            }
            median_latency = [pscustomobject]@{
                passed = $LatencyPassed; baseline_seconds = $BaselineMedian; orchestrated_seconds = $OrchestratedMedian
                overhead_percent = $Overhead; threshold_percent = 25.0
            }
            recovery = [pscustomobject]@{ passed = $RecoveryPassed; total = $RecoveryTotal; per_route_maximum = 1; aggregate_maximum = 1 }
            source_cleanliness = [pscustomobject]@{ passed = $SourcePassed; dirty_before = $SourceDirtyBefore; dirty_after = $SourceDirtyAfter }
            clone_safety = [pscustomobject]@{ passed = $CloneSafetyOk; observable_only = $true }
            manifest_safety = [pscustomobject]@{ passed = $ManifestSafetyOk; observable_only = $true }
            role_profiles = [pscustomobject]@{ passed = $ProfileEvidence.valid; observable_only = $true }
            summary_input = [pscustomobject]@{
                passed = $SummaryInput.valid
                row_count = $SummaryInput.row_count
                sha256 = $SummaryInput.sha256
            }
        }
        errors = @($Errors | Select-Object -Unique)
    }
}

function Write-PilotAcceptanceArtifact {
    param(
        [Parameter(Mandatory = $true)][pscustomobject]$Result,
        [Parameter(Mandatory = $true)][string]$Path
    )
    $Parent = Split-Path -Parent $Path
    if ([string]::IsNullOrWhiteSpace($Parent) -or -not (Test-Path -LiteralPath $Parent -PathType Container)) {
        throw 'Acceptance artifact parent directory must already exist.'
    }
    $Result | ConvertTo-Json -Depth 16 | Set-Content -Encoding UTF8 -LiteralPath $Path
}
