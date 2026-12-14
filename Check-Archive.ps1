# Check-Archive.ps1 - checks which failed videos exist in web archives (no downloading)
# ASCII only. Requires Tak-Common.ps1 in the same folder.

param(
    [string]$o,
    [string]$s = 'failed',
    [string]$v,
    [string]$e,
    [string]$t = '1',
    [switch]$h
)

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
$common = Join-Path $ScriptDir 'Tak-Common.ps1'
if (-not (Test-Path -LiteralPath $common)) {
    Write-Host "ERROR: Tak-Common.ps1 not found next to this script ($ScriptDir)" -ForegroundColor Red
    exit 1
}
. $common

function Show-Help {
    Write-Host "Usage: .\Check-Archive.ps1 [-o DIR] [-s failed|permanent|all] [-v IDS] [-e FILE] [-t SEC]"
    Write-Host ""
    Write-Host "  -o DIR       Music folder (default: current)"
    Write-Host "  -s SOURCE    failed, permanent or all (default: failed)"
    Write-Host "  -v IDS       Comma separated video IDs"
    Write-Host "  -e FILE      Export results ('default' = .TakData\archive_check_results.txt)"
    Write-Host "  -t SEC       Delay between lookups (default: 1)"
}

if ($h) { Show-Help; exit 0 }

$Delay = ConvertTo-IntOrNull $t
if ($Delay -eq $null -or $Delay -lt 0) { Write-Red "ERROR: Invalid delay"; exit 1 }
$s = $s.ToLower()
if (@('failed', 'permanent', 'all') -notcontains $s) { Write-Red "ERROR: Invalid source '$s'"; exit 1 }

$OutputDir = Resolve-OutputDir $o
$TakDataPath = Join-Path $OutputDir $TakDataDir

$ids = @()
if ($v) {
    $ids = @($v -split '[,\s]+' | Where-Object { $_ })
} else {
    $files = switch ($s) { 'failed' { @('failed_ids.txt') } 'permanent' { @('permanently_failed_ids.txt') } default { @('failed_ids.txt', 'permanently_failed_ids.txt') } }
    foreach ($f in $files) {
        $path = Join-Path $TakDataPath $f
        if (Test-Path -LiteralPath $path) { $ids += @([System.IO.File]::ReadAllLines($path) | ForEach-Object { $_.Trim() } | Where-Object { $_ }) }
        else { Write-Yellow "Not found: $path" }
    }
}
$ids = @($ids | Select-Object -Unique)
if ($ids.Count -eq 0) { Write-Green "Nothing to check."; exit 0 }

$ExportFile = $null
if ($e) {
    if ($e -eq 'default') { $ExportFile = Join-Path (Get-TakDataPath -OutputDir $OutputDir) 'archive_check_results.txt' }
    else { $ExportFile = [System.IO.Path]::GetFullPath((Join-Path (Get-Location).Path $e)) }
}

Write-Green "========================================="
Write-Green "Archive Check"
Write-Green "========================================="
Write-Host "Videos: $($ids.Count)"
Write-Host ""

$results = @()
$found = 0; $meta = 0; $missing = 0; $onyt = 0; $errors = 0; $i = 0
foreach ($id in $ids) {
    $i++
    Write-Host "[$i/$($ids.Count)] $id"
    $info = Get-ArchiveInfo -VideoId $id
    switch ($info.Status) {
        'found' {
            $found++
            Write-Green "    Found ($($info.Links.Count))"
            foreach ($l in $info.Links) { Write-Host "      $($l.Kind) ($($l.Source)): $($l.Url)" }
        }
        'onyoutube' { $onyt++;    Write-Host   "    Still on YouTube" }
        'metaonly'  { $meta++;    Write-Yellow "    Metadata only" }
        'error'     { $errors++;  Write-Red    "    Error: $($info.Error)" }
        default     { $missing++; Write-Host   "    Not archived" }
    }
    $results += [pscustomobject]@{ Id = $id; Status = $info.Status; Links = $info.Links; Error = $info.Error }
    if ($Delay -gt 0 -and $i -lt $ids.Count) { Start-Sleep -Seconds $Delay }
}

$summary = "Checked: $($ids.Count)  Found: $found  Still on YouTube: $onyt  Metadata only: $meta  Not archived: $missing  Errors: $errors"
Write-Host ""
Write-Green "========================================="
Write-Host $summary

if ($ExportFile) {
    $labels = @{ found = 'FOUND'; onyoutube = 'STILL ON YOUTUBE'; metaonly = 'METADATA ONLY'; notfound = 'NOT ARCHIVED'; error = 'ERROR' }
    $lines = @("Tak Playlist Downloader - Archive Check", "Date: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')",
               "Folder: $OutputDir", $summary, "")
    foreach ($r in $results) {
        $line = "$($r.Id)  $($labels[$r.Status])"
        if ($r.Status -eq 'error' -and $r.Error) { $line += " ($($r.Error))" }
        $lines += $line
        foreach ($l in $r.Links) { $lines += "    $($l.Kind) ($($l.Source)): $($l.Url)" }
    }
    try {
        [System.IO.File]::WriteAllLines($ExportFile, [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
        Write-Green "Exported: $ExportFile"
    } catch {
        Write-Red "ERROR: Could not write $ExportFile : $($_.Exception.Message)"
        exit 1
    }
}
exit 0
