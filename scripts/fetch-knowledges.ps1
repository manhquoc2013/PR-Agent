#Requires -Version 5.1
<#
.SYNOPSIS
    Restores or updates the vendored reference library in `knowledges/` from its
    upstream GitHub repositories and local design assets.

.DESCRIPTION
    `knowledges/` is a read-only reference library (never imported into PR-Agent)
    and is intentionally untracked by git. This script reads
    `scripts/knowledges-sources.json` and, for every repository entry:

      * missing path            -> shallow clone of the upstream repository
      * existing git clone      -> shallow fetch + hard reset to the fetched tip
      * existing plain directory-> skipped (local vendored copy), unless -Force
                                   is given, in which case it is replaced

    Local design assets listed in `local_assets` are copied from `scripts/`
    into `knowledges/` after the clones so a fresh checkout can restore the
    sidecar design without attaching `knowledges/` to git.

    Use -DryRun to preview every git and copy command without touching the disk.

.PARAMETER Root
    Target directory that holds the library. Defaults to `<repo>/knowledges`.

.PARAMETER Only
    Restrict the run to matching entries (by name or path, case-insensitive).

.PARAMETER Force
    Replace a path that exists but is not a git clone. This deletes the local
    directory before cloning, so use it only for paths you can re-download.

.PARAMETER DryRun
    Print the git and copy commands that would run, without executing them.

.EXAMPLE
    powershell -File scripts/fetch-knowledges.ps1 -DryRun

.EXAMPLE
    powershell -File scripts/fetch-knowledges.ps1 -Only kodus-graph

.OUTPUTS
    Exit code 0 when every selected entry is present/updated, 1 otherwise.
#>
[CmdletBinding()]
param(
    [string]$Root,
    [string[]]$Only = @(),
    [switch]$Force,
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# --- Constants (single source of truth; no magic values below) -------------
$script:ManifestFileName = 'knowledges-sources.json'
$script:ManifestSchemaVersion = 1
$script:CloneDepth = 1
$script:GitExecutable = 'git'
$script:ExitSuccess = 0
$script:ExitFailure = 1
$script:LocalAssetsProperty = 'local_assets'

$script:ExitCode = $script:ExitSuccess
$script:Counts = @{ Cloned = 0; Updated = 0; Unchanged = 0; Skipped = 0; Failed = 0; Copied = 0 }

function Invoke-Git {
    <#
    .SYNOPSIS
        Runs git with an argument array and returns its exit code plus output.
    #>
    param(
        [Parameter(Mandatory = $true)]
        [string[]]$GitArguments,
        [string]$WorkingDirectory
    )

    $previousErrorAction = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $output = if ($WorkingDirectory) {
            & $script:GitExecutable -C $WorkingDirectory @GitArguments 2>&1
        }
        else {
            & $script:GitExecutable @GitArguments 2>&1
        }
    }
    finally {
        $ErrorActionPreference = $previousErrorAction
    }

    return [pscustomobject]@{
        ExitCode = $LASTEXITCODE
        Output   = @($output | ForEach-Object { $_.ToString() })
    }
}

function Format-GitCommand {
    param([string[]]$GitArguments, [string]$WorkingDirectory)

    $prefix = if ($WorkingDirectory) { "$script:GitExecutable -C `"$WorkingDirectory`" " } else { "$script:GitExecutable " }
    $rendered = $GitArguments | ForEach-Object { if ($_ -match '\s') { "`"$_`"" } else { $_ } }
    return $prefix + ($rendered -join ' ')
}

function Test-SafeRelativePath {
    <#
    .SYNOPSIS
        Rejects absolute paths and parent-directory traversal from the manifest.
    #>
    param([string]$Path)

    if ([string]::IsNullOrWhiteSpace($Path)) { return $false }
    if ([System.IO.Path]::IsPathRooted($Path)) { return $false }

    $segments = $Path -split '[\\/]'
    return ($segments -notcontains '..')
}

function Test-IsGitCheckout {
    param([string]$Path)
    return (Test-Path -LiteralPath (Join-Path $Path '.git'))
}

function Get-NormalizedUrl {
    <#
    .SYNOPSIS
        Normalizes a repository URL for comparison (drops trailing slash and .git).
    #>
    param([string]$Url)

    $normalized = $Url.Trim().TrimEnd('/')
    if ($normalized.EndsWith('.git', [System.StringComparison]::OrdinalIgnoreCase)) {
        $normalized = $normalized.Substring(0, $normalized.Length - 4)
    }
    return $normalized
}

function Test-OriginMatches {
    param([string]$TargetPath, [string]$ExpectedRepo)

    $result = Invoke-Git -GitArguments @('remote', 'get-url', 'origin') -WorkingDirectory $TargetPath
    if ($result.ExitCode -ne 0 -or $result.Output.Count -eq 0) { return $false }

    $actual = Get-NormalizedUrl -Url $result.Output[0]
    $expected = Get-NormalizedUrl -Url $ExpectedRepo
    return [string]::Equals($actual, $expected, [System.StringComparison]::OrdinalIgnoreCase)
}

function Test-SelectedByOnly {
    param([string]$Name, [string]$Path)

    if ($Only.Count -eq 0) { return $true }
    $matchesName = $Only | Where-Object { [string]::Equals($_, $Name, [System.StringComparison]::OrdinalIgnoreCase) }
    $matchesPath = $Only | Where-Object { [string]::Equals($_, $Path, [System.StringComparison]::OrdinalIgnoreCase) }
    return [bool]($matchesName -or $matchesPath)
}

function New-Clone {
    param([string]$Path, [string]$Repo)

    $cloneArguments = @('clone', "--depth=$script:CloneDepth", '--single-branch', $Repo, $Path)

    if ($DryRun) {
        Write-Host "  [plan] $(Format-GitCommand -GitArguments $cloneArguments)"
        $script:Counts.Cloned++
        return $true
    }

    $parent = Split-Path -Parent $Path
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }

    $result = Invoke-Git -GitArguments $cloneArguments
    if ($result.ExitCode -ne 0) {
        Write-Host "  [fail] clone $Repo"
        $result.Output | ForEach-Object { Write-Host "         $_" }
        $script:Counts.Failed++
        $script:ExitCode = $script:ExitFailure
        return $false
    }

    Write-Host "  [ok] cloned $Repo"
    $script:Counts.Cloned++
    return $true
}

function Update-Clone {
    param([string]$Path, [string]$Repo)

    $fetchArguments = @('fetch', "--depth=$script:CloneDepth", 'origin', 'HEAD')
    $resetArguments = @('reset', '--hard', 'FETCH_HEAD')

    if ($DryRun) {
        Write-Host "  [plan] $(Format-GitCommand -GitArguments $fetchArguments -WorkingDirectory $Path)"
        Write-Host "  [plan] $(Format-GitCommand -GitArguments $resetArguments -WorkingDirectory $Path)"
        $script:Counts.Updated++
        return $true
    }

    $headBefore = (Invoke-Git -GitArguments @('rev-parse', 'HEAD') -WorkingDirectory $Path).Output

    $fetch = Invoke-Git -GitArguments $fetchArguments -WorkingDirectory $Path
    if ($fetch.ExitCode -ne 0) {
        Write-Host "  [fail] fetch $Repo"
        $fetch.Output | ForEach-Object { Write-Host "         $_" }
        $script:Counts.Failed++
        $script:ExitCode = $script:ExitFailure
        return $false
    }

    $reset = Invoke-Git -GitArguments $resetArguments -WorkingDirectory $Path
    if ($reset.ExitCode -ne 0) {
        Write-Host "  [fail] reset $Repo"
        $reset.Output | ForEach-Object { Write-Host "         $_" }
        $script:Counts.Failed++
        $script:ExitCode = $script:ExitFailure
        return $false
    }

    $headAfter = (Invoke-Git -GitArguments @('rev-parse', 'HEAD') -WorkingDirectory $Path).Output
    if ($headBefore.Count -gt 0 -and $headAfter.Count -gt 0 -and $headBefore[0] -eq $headAfter[0]) {
        Write-Host "  [ok] up to date $Repo"
        $script:Counts.Unchanged++
    }
    else {
        Write-Host "  [ok] updated $Repo"
        $script:Counts.Updated++
    }
    return $true
}

function Resolve-Entries {
    param([object[]]$Repositories)

    $selected = @()
    foreach ($entry in $Repositories) {
        $hasName = $entry.PSObject.Properties.Name -contains 'name'
        $hasPath = $entry.PSObject.Properties.Name -contains 'path'
        $hasRepo = $entry.PSObject.Properties.Name -contains 'repo'

        if (-not ($hasName -and $hasPath -and $hasRepo)) {
            Write-Host '  [fail] manifest entry is missing name/path/repo'
            $script:ExitCode = $script:ExitFailure
            continue
        }

        if (-not (Test-SafeRelativePath -Path $entry.path)) {
            Write-Host "  [fail] unsafe path in manifest: $($entry.path)"
            $script:ExitCode = $script:ExitFailure
            continue
        }

        if (-not (Test-SelectedByOnly -Name $entry.name -Path $entry.path)) { continue }

        $selected += $entry
    }
    return $selected
}

function Restore-LocalAssets {
    param(
        [object]$Manifest,
        [string]$TargetRoot
    )

    if ($Manifest.PSObject.Properties.Name -notcontains $script:LocalAssetsProperty) {
        return
    }

    foreach ($asset in @($Manifest.local_assets)) {
        $hasName = $asset.PSObject.Properties.Name -contains 'name'
        $hasSource = $asset.PSObject.Properties.Name -contains 'source'
        $hasPath = $asset.PSObject.Properties.Name -contains 'path'
        if (-not ($hasName -and $hasSource -and $hasPath)) {
            Write-Host '  [fail] local_assets entry is missing name/source/path'
            $script:ExitCode = $script:ExitFailure
            continue
        }

        if (-not (Test-SafeRelativePath -Path $asset.source) -or -not (Test-SafeRelativePath -Path $asset.path)) {
            Write-Host "  [fail] unsafe local asset path: $($asset.name)"
            $script:ExitCode = $script:ExitFailure
            continue
        }

        if (-not (Test-SelectedByOnly -Name $asset.name -Path $asset.path)) { continue }

        $sourceRelative = $asset.source.Replace('\', '/').Replace('/', [System.IO.Path]::DirectorySeparatorChar)
        $targetRelative = $asset.path.Replace('\', '/').Replace('/', [System.IO.Path]::DirectorySeparatorChar)
        $sourcePath = Join-Path $PSScriptRoot $sourceRelative
        $targetPath = Join-Path $TargetRoot $targetRelative

        Write-Host ''
        Write-Host "$($asset.name) -> $targetRelative"

        if (-not (Test-Path -LiteralPath $sourcePath)) {
            Write-Host "  [fail] local asset source not found: $sourcePath"
            $script:Counts.Failed++
            $script:ExitCode = $script:ExitFailure
            continue
        }

        if ($DryRun) {
            Write-Host "  [plan] Copy-Item -Recurse -Force '$sourcePath' '$targetPath'"
            $script:Counts.Copied++
            continue
        }

        $parent = Split-Path -Parent $targetPath
        if ($parent -and -not (Test-Path -LiteralPath $parent)) {
            New-Item -ItemType Directory -Path $parent -Force | Out-Null
        }
        if (Test-Path -LiteralPath $targetPath) {
            Remove-Item -LiteralPath $targetPath -Recurse -Force
        }
        Copy-Item -LiteralPath $sourcePath -Destination $targetPath -Recurse -Force
        Write-Host "  [ok] copied local asset $($asset.name)"
        $script:Counts.Copied++
    }
}

# --- Main ------------------------------------------------------------------
$repoRoot = Split-Path -Parent $PSScriptRoot
$targetRoot = if ($Root) { $Root } else { Join-Path $repoRoot 'knowledges' }
$manifestPath = Join-Path $PSScriptRoot $script:ManifestFileName

if (-not (Get-Command $script:GitExecutable -ErrorAction SilentlyContinue)) {
    Write-Host "[fail] '$script:GitExecutable' is not on PATH"
    exit $script:ExitFailure
}

if (-not (Test-Path -LiteralPath $manifestPath)) {
    Write-Host "[fail] manifest not found: $manifestPath"
    exit $script:ExitFailure
}

$manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
if ($manifest.schema_version -ne $script:ManifestSchemaVersion) {
    Write-Host "[fail] unsupported manifest schema_version: $($manifest.schema_version)"
    exit $script:ExitFailure
}

$entries = @(Resolve-Entries -Repositories @($manifest.repositories))
Write-Host "Manifest : $manifestPath"
Write-Host "Target   : $targetRoot"
Write-Host "Entries  : $($entries.Count)$(if ($DryRun) { ' (dry run)' })"

if (-not (Test-Path -LiteralPath $targetRoot)) {
    if ($DryRun) {
        Write-Host "  [plan] New-Item -ItemType Directory '$targetRoot'"
    }
    else {
        New-Item -ItemType Directory -Path $targetRoot -Force | Out-Null
    }
}

foreach ($entry in $entries) {
    $relativePath = $entry.path.Replace('\', '/').Replace('/', [System.IO.Path]::DirectorySeparatorChar)
    $targetPath = Join-Path $targetRoot $relativePath
    Write-Host ''
    Write-Host "$($entry.name) -> $relativePath"

    if (Test-Path -LiteralPath $targetPath) {
        if (Test-IsGitCheckout -Path $targetPath) {
            if (-not (Test-OriginMatches -TargetPath $targetPath -ExpectedRepo $entry.repo)) {
                Write-Host "  [fail] existing clone points elsewhere (expected $($entry.repo)); re-run with -Force to replace"
                $script:Counts.Failed++
                $script:ExitCode = $script:ExitFailure
                continue
            }
            Update-Clone -Path $targetPath -Repo $entry.repo | Out-Null
        }
        elseif ($Force) {
            Write-Host "  [warn] replacing local copy with a fresh clone"
            if (-not $DryRun) {
                Remove-Item -LiteralPath $targetPath -Recurse -Force
            }
            New-Clone -Path $targetPath -Repo $entry.repo | Out-Null
        }
        else {
            Write-Host '  [skip] local copy is not a git clone (use -Force to replace it)'
            $script:Counts.Skipped++
        }
    }
    else {
        New-Clone -Path $targetPath -Repo $entry.repo | Out-Null
    }
}

Restore-LocalAssets -Manifest $manifest -TargetRoot $targetRoot

Write-Host ''
Write-Host ("Summary: cloned={0} updated={1} unchanged={2} skipped={3} copied={4} failed={5}" -f `
        $script:Counts.Cloned, $script:Counts.Updated, $script:Counts.Unchanged, $script:Counts.Skipped, $script:Counts.Copied, $script:Counts.Failed)

exit $script:ExitCode
