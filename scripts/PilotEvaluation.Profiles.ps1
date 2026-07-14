$script:PilotProfileMaxBytes = 65536
$script:PilotProfileNames = @('default', 'p2-worker-luna-reviewer-medium')
$script:PilotProfileRoles = @('deep-reasoner', 'worker', 'runner', 'reviewer')
$script:PilotProfileFields = @('model', 'reasoning_effort')
$script:PilotProfileFixedSandboxes = @{
    'deep-reasoner' = 'read-only'
    'worker' = 'workspace-write'
    'runner' = 'read-only'
    'reviewer' = 'read-only'
}
$script:PilotProfileExpectedTuples = @{
    'default' = @{
        'deep-reasoner' = @('gpt-5.6-sol', 'xhigh')
        'worker' = @('gpt-5.6-terra', 'medium')
        'runner' = @('gpt-5.6-luna', 'low')
        'reviewer' = @('gpt-5.6-terra', 'high')
    }
    'p2-worker-luna-reviewer-medium' = @{
        'deep-reasoner' = @('gpt-5.6-sol', 'xhigh')
        'worker' = @('gpt-5.6-luna', 'medium')
        'runner' = @('gpt-5.6-luna', 'medium')
        'reviewer' = @('gpt-5.6-terra', 'medium')
    }
}

function Initialize-PilotResolvedProfileType {
    if ($null -ne ('PilotResolvedRoleProfile' -as [type])) {
        return
    }
    Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;

public sealed class PilotResolvedRoleTuple
{
    private readonly string valueRole;
    private readonly string valueModel;
    private readonly string valueReasoningEffort;

    public string role { get { return valueRole; } }
    public string model { get { return valueModel; } }
    public string reasoning_effort { get { return valueReasoningEffort; } }

    public PilotResolvedRoleTuple(string role, string model, string reasoningEffort)
    {
        this.valueRole = role;
        this.valueModel = model;
        this.valueReasoningEffort = reasoningEffort;
    }
}

public sealed class PilotResolvedRoleProfile
{
    private readonly string valueName;
    private readonly string valueSha256;
    private readonly ReadOnlyCollection<PilotResolvedRoleTuple> valueTuples;

    public string name { get { return valueName; } }
    public string sha256 { get { return valueSha256; } }
    public ReadOnlyCollection<PilotResolvedRoleTuple> tuples { get { return valueTuples; } }

    public PilotResolvedRoleProfile(
        string name,
        string sha256,
        IEnumerable<PilotResolvedRoleTuple> tuples)
    {
        this.valueName = name;
        this.valueSha256 = sha256;
        this.valueTuples = new List<PilotResolvedRoleTuple>(tuples).AsReadOnly();
    }
}
'@
}

function Get-PilotProfileManifestText {
    param([Parameter(Mandatory = $true)][string]$Root)

    $RootPath = [System.IO.Path]::GetFullPath($Root)
    $ManifestPath = [System.IO.Path]::GetFullPath((Join-Path $RootPath 'references\pilot-role-profiles.toml'))
    if (-not (Test-PilotReparseSafePath -Root $RootPath -Path $ManifestPath)) {
        throw 'Pilot role-profile manifest must be a regular, non-reparse file beneath the workspace root.'
    }
    $Stream = $null
    try {
        $Stream = Open-PilotLockedFile -Path $ManifestPath
        if (-not (Test-PilotReparseSafePath -Root $RootPath -Path $ManifestPath)) {
            throw 'Pilot role-profile manifest changed while opening.'
        }
        if ($Stream.Length -gt $script:PilotProfileMaxBytes) {
            throw "Pilot role-profile manifest exceeds $script:PilotProfileMaxBytes bytes."
        }
        $Bytes = [byte[]]::new([int]$Stream.Length)
        $Offset = 0
        while ($Offset -lt $Bytes.Length) {
            $Read = $Stream.Read($Bytes, $Offset, $Bytes.Length - $Offset)
            if ($Read -le 0) {
                throw 'Pilot role-profile manifest could not be read completely.'
            }
            $Offset += $Read
        }
        if (-not (Test-PilotReparseSafePath -Root $RootPath -Path $ManifestPath)) {
            throw 'Pilot role-profile manifest changed while reading.'
        }
        return [System.Text.UTF8Encoding]::new($false, $true).GetString($Bytes)
    }
    finally {
        if ($null -ne $Stream) { $Stream.Dispose() }
    }
}

function Read-PilotRoleProfileManifest {
    param([Parameter(Mandatory = $true)][string]$Root)

    $Profiles = @{}
    $CurrentProfile = ''
    $CurrentRole = ''
    $Text = Get-PilotProfileManifestText -Root $Root
    foreach ($Line in ($Text -split "`r?`n")) {
        $Trimmed = $Line.Trim()
        if ([string]::IsNullOrWhiteSpace($Trimmed) -or $Trimmed.StartsWith('#')) {
            continue
        }
        $Header = [regex]::Match(
            $Trimmed,
            '^\[profile\.([A-Za-z0-9][A-Za-z0-9-]{0,63})\.([a-z][a-z-]{0,63})\]$'
        )
        if ($Header.Success) {
            $CurrentProfile = [string]$Header.Groups[1].Value
            $CurrentRole = [string]$Header.Groups[2].Value
            if ($CurrentProfile -cnotin $script:PilotProfileNames) {
                throw "Pilot role-profile manifest contains an unknown profile '$CurrentProfile'."
            }
            if ($CurrentRole -cnotin $script:PilotProfileRoles) {
                throw "Pilot role-profile manifest contains an unknown role '$CurrentRole'."
            }
            if (-not $Profiles.ContainsKey($CurrentProfile)) {
                $Profiles[$CurrentProfile] = @{}
            }
            if ($Profiles[$CurrentProfile].ContainsKey($CurrentRole)) {
                throw "Pilot role-profile manifest contains duplicate role '$CurrentRole' for '$CurrentProfile'."
            }
            $Profiles[$CurrentProfile][$CurrentRole] = @{}
            continue
        }
        $Field = [regex]::Match($Trimmed, '^(model|reasoning_effort)\s*=\s*"([^"]*)"$')
        if (-not $Field.Success -or [string]::IsNullOrWhiteSpace($CurrentProfile)) {
            throw "Pilot role-profile manifest contains malformed or unsupported TOML: $Trimmed"
        }
        $Name = [string]$Field.Groups[1].Value
        $Value = [string]$Field.Groups[2].Value
        if ($Name -cnotin $script:PilotProfileFields) {
            throw "Pilot role-profile manifest contains unsupported field '$Name'."
        }
        $Values = $Profiles[$CurrentProfile][$CurrentRole]
        if ($Values.ContainsKey($Name)) {
            throw "Pilot role-profile manifest contains duplicate $Name for '$CurrentProfile/$CurrentRole'."
        }
        if ([string]::IsNullOrWhiteSpace($Value)) {
            throw "Pilot role-profile manifest contains a blank $Name for '$CurrentProfile/$CurrentRole'."
        }
        $Values[$Name] = $Value
    }
    foreach ($ProfileName in $script:PilotProfileNames) {
        if (-not $Profiles.ContainsKey($ProfileName)) {
            throw "Pilot role-profile manifest is missing required profile '$ProfileName'."
        }
        foreach ($Role in $script:PilotProfileRoles) {
            if (-not $Profiles[$ProfileName].ContainsKey($Role)) {
                throw "Pilot role-profile manifest is missing required role '$Role' for '$ProfileName'."
            }
            $Values = $Profiles[$ProfileName][$Role]
            foreach ($FieldName in $script:PilotProfileFields) {
                if (-not $Values.ContainsKey($FieldName) -or [string]::IsNullOrWhiteSpace([string]$Values[$FieldName])) {
                    throw "Pilot role-profile manifest is missing required $FieldName for '$ProfileName/$Role'."
                }
            }
            $Expected = $script:PilotProfileExpectedTuples[$ProfileName][$Role]
            if (
                [string]$Values.model -cne [string]$Expected[0] -or
                [string]$Values.reasoning_effort -cne [string]$Expected[1]
            ) {
                throw "Pilot role-profile manifest tuple for '$ProfileName/$Role' does not match the source-controlled contract."
            }
        }
    }
    return $Profiles
}

function Get-PilotRoleProfileHash {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][hashtable]$Profile
    )

    $Lines = [System.Collections.Generic.List[string]]::new()
    $Lines.Add("name=$Name")
    foreach ($Role in $script:PilotProfileRoles) {
        $Tuple = $Profile[$Role]
        $Lines.Add("role=$Role;model=$($Tuple.model);reasoning_effort=$($Tuple.reasoning_effort)")
    }
    $Hash = [System.Security.Cryptography.SHA256]::Create()
    try {
        return ConvertTo-PilotHex -Bytes $Hash.ComputeHash(
            [System.Text.UTF8Encoding]::new($false).GetBytes(($Lines -join "`n"))
        )
    }
    finally {
        $Hash.Dispose()
    }
}

function Resolve-PilotRoleProfile {
    param(
        [Parameter(Mandatory = $true)][string]$Root,
        [Parameter(Mandatory = $true)][AllowNull()][object]$RoleProfile
    )

    if ($RoleProfile -isnot [string] -or [string]::IsNullOrWhiteSpace($RoleProfile)) {
        throw 'Pilot role profile name must be a non-blank string.'
    }
    if ($RoleProfile -cnotin $script:PilotProfileNames) {
        throw "Pilot role profile '$RoleProfile' is not allowlisted."
    }
    $Profiles = Read-PilotRoleProfileManifest -Root $Root
    $Profile = $Profiles[$RoleProfile]
    Initialize-PilotResolvedProfileType
    $Tuples = [System.Collections.Generic.List[PilotResolvedRoleTuple]]::new()
    foreach ($Role in $script:PilotProfileRoles) {
        $Tuple = $Profile[$Role]
        $Tuples.Add([PilotResolvedRoleTuple]::new(
            $Role,
            [string]$Tuple.model,
            [string]$Tuple.reasoning_effort
        ))
    }
    return [PilotResolvedRoleProfile]::new(
        [string]$RoleProfile,
        (Get-PilotRoleProfileHash -Name $RoleProfile -Profile $Profile),
        $Tuples
    )
}

function Resolve-PilotCanonicalRoleProfile {
    <#
    Re-resolve an untrusted profile object by name and require a byte-for-byte
    match with the repository-controlled profile contract before it is used.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Root,
        [Parameter(Mandatory = $true)][AllowNull()][object]$ResolvedPilotRoleProfile
    )

    $ProfileType = 'PilotResolvedRoleProfile' -as [type]
    if ($null -eq $ProfileType -or $null -eq $ResolvedPilotRoleProfile -or
        $ResolvedPilotRoleProfile.GetType() -ne $ProfileType) {
        throw 'Pilot role profile must be a resolver-produced immutable profile.'
    }
    if ($ResolvedPilotRoleProfile.name -isnot [string] -or
        [string]::IsNullOrWhiteSpace([string]$ResolvedPilotRoleProfile.name) -or
        $ResolvedPilotRoleProfile.sha256 -isnot [string] -or
        $ResolvedPilotRoleProfile.sha256 -cnotmatch '^[0-9a-f]{64}$') {
        throw 'Pilot role profile provenance fields are invalid.'
    }
    $Canonical = Resolve-PilotRoleProfile -Root $Root -RoleProfile ([string]$ResolvedPilotRoleProfile.name)
    if (
        $ResolvedPilotRoleProfile.name -cne $Canonical.name -or
        $ResolvedPilotRoleProfile.sha256 -cne $Canonical.sha256 -or
        @($ResolvedPilotRoleProfile.tuples).Count -ne $script:PilotProfileRoles.Count
    ) {
        throw 'Pilot role profile does not match the canonical source-controlled profile.'
    }
    for ($Index = 0; $Index -lt $script:PilotProfileRoles.Count; $Index++) {
        $Actual = @($ResolvedPilotRoleProfile.tuples)[$Index]
        $Expected = @($Canonical.tuples)[$Index]
        if (
            $null -eq $Actual -or
            $Actual.role -isnot [string] -or
            $Actual.model -isnot [string] -or
            $Actual.reasoning_effort -isnot [string] -or
            $Actual.role -cne $Expected.role -or
            $Actual.model -cne $Expected.model -or
            $Actual.reasoning_effort -cne $Expected.reasoning_effort -or
            $Actual.role -cne $script:PilotProfileRoles[$Index] -or
            -not $script:PilotProfileFixedSandboxes.ContainsKey([string]$Actual.role)
        ) {
            throw 'Pilot role profile tuples do not match the canonical fixed-policy contract.'
        }
    }
    return $Canonical
}
