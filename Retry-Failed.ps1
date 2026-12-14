# Retry-Failed.ps1 - retries videos in .TakData\failed_ids.txt (YouTube, then archives)
# ASCII only. Requires Tak-Common.ps1 in the same folder.

param(
    [string]$o,
    [string]$t,
    [string]$f,
    [string]$q,
    [string]$b,
    [string]$c,
    [switch]$h
)

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
$common = Join-Path $ScriptDir 'Tak-Common.ps1'
if (-not (Test-Path -LiteralPath $common)) {
    Write-Host "ERROR: Tak-Common.ps1 not found in $ScriptDir" -ForegroundColor Red
    exit 1
}
. $common

function Show-Help {
    Write-Host "Usage: .\Retry-Failed.ps1 [-o DIR] [-t SEC] [-f FORMAT] [-q QUALITY] [-b BROWSER]"
    Write-Host ""
    Write-Host "  -o DIR       Music folder (default: current)"
    Write-Host "  -t SEC       Delay between retries"
    Write-Host "  -f FORMAT    Output format"
    Write-Host "  -q QUALITY   low, mid, high"
    Write-Host "  -b BROWSER   $($ValidBrowsers -join ', ')"
    Write-Host "  -c FILE      Cookies file (default: cookies.txt next to the scripts, if present)"
    Write-Host ""
    Write-Host "Defaults come from the folder's saved settings."
}

if ($h) { Show-Help; exit 0 }

$OutputDir = Resolve-OutputDir $o
$TakDataPath = Get-TakDataPath -OutputDir $OutputDir
$ConfigFile = Join-Path $TakDataPath 'download_config.json'
$saved = Read-TakConfig $ConfigFile

$SleepInterval = if ($PSBoundParameters.ContainsKey('t')) { ConvertTo-IntOrNull $t } elseif ($saved -and $null -ne $saved.SleepInterval) { ConvertTo-IntOrNull $saved.SleepInterval } else { 11 }
$Format  = if ($PSBoundParameters.ContainsKey('f')) { $f } elseif ($saved -and $saved.Format) { "$($saved.Format)" } else { 'mp3' }
$Quality = if ($PSBoundParameters.ContainsKey('q')) { $q } elseif ($saved -and $saved.Quality) { "$($saved.Quality)" } else { 'mid' }
$Browser = if ($PSBoundParameters.ContainsKey('b')) { $b } elseif ($saved -and $saved.Browser) { "$($saved.Browser)" } else { 'auto' }
$Format = $Format.ToLower(); $Quality = $Quality.ToLower(); $Browser = $Browser.ToLower()

if ($null -eq $SleepInterval -or $SleepInterval -lt 0) { Write-Red "ERROR: Invalid delay"; exit 1 }
if (@('low', 'mid', 'high') -notcontains $Quality) { Write-Red "ERROR: Invalid quality '$Quality'"; exit 1 }
if (($AudioFormats + $VideoFormats) -notcontains $Format) { Write-Red "ERROR: Unsupported format '$Format'"; exit 1 }
if ($ValidBrowsers -notcontains $Browser) { Write-Yellow "[!] Browser '$Browser' not supported on Windows, using auto"; $Browser = 'auto' }

$DownloadedLog        = Join-Path $TakDataPath 'downloaded_ids.txt'
$FailedLog            = Join-Path $TakDataPath 'failed_ids.txt'
$PermanentlyFailedLog = Join-Path $TakDataPath 'permanently_failed_ids.txt'
$RecoveredLog         = Join-Path $TakDataPath 'recovered_ids.txt'
$StagingRoot          = Join-Path $TakDataPath 'staging'

$Downloaded = Read-IdSet $DownloadedLog
$Failed     = Read-IdSet $FailedLog
$PermFailed = Read-IdSet $PermanentlyFailedLog
$Recovered  = Read-IdSet $RecoveredLog

Write-Green "========================================="
Write-Green "Retry Failed"
Write-Green "========================================="
Write-Host "Output: $OutputDir"
Write-Host "Format: $Format   Quality: $Quality   Delay: ${SleepInterval}s"
Write-Host ""

$RetryList = @($Failed | Where-Object { -not $Downloaded.Contains($_) -and -not $Recovered.Contains($_) -and -not $PermFailed.Contains($_) } | Sort-Object)
foreach ($id in @($Failed)) {
    if ($Downloaded.Contains($id) -or $Recovered.Contains($id) -or $PermFailed.Contains($id)) { Remove-Id $Failed $FailedLog $id }
}

if ($RetryList.Count -eq 0) {
    Write-Green "Nothing to retry."
    exit 0
}

New-Item -ItemType Directory -Path $StagingRoot -Force | Out-Null
$YtDlpExe = Install-YtDlp -ScriptDir $ScriptDir
$FfmpegExe = Install-Ffmpeg -ScriptDir $ScriptDir
Install-Deno -ScriptDir $ScriptDir
$env:PATH = "$ScriptDir;$env:PATH"
$FormatArgs = Get-FormatArgs -Format $Format -Quality $Quality
Initialize-Cookies -Browser $Browser -CookieFile $c

if (-not (Test-Internet)) { Wait-ForInternet -MaxWait 0 }

$Total = $RetryList.Count
Write-Host "Videos: $Total"

$Current = 0; $Success = 0; $RecoveredCount = 0; $StillFailed = 0; $NewlyPermanent = 0

foreach ($video_id in $RetryList) {
    $Current++
    Write-Host ""
    Write-Yellow "[$Current/$Total] $video_id"
    if (-not (Test-Internet)) { Wait-ForInternet -MaxWait 0 }

    $staging = Join-Path $StagingRoot $video_id
    New-Item -ItemType Directory -Path $staging -Force | Out-Null

    $res = Invoke-YouTubeDownload -VideoId $video_id -StagingDir $staging -FormatArgs $FormatArgs
    $final = $null
    if ($res.Success) { $final = Complete-StagedDownload -StagingDir $staging -OutputDir $OutputDir -Format $Format -Quality $Quality }

    if ($final) {
        Write-Green "  [OK] $(Split-Path $final -Leaf)"
        Add-Id $Downloaded $DownloadedLog $video_id
        Remove-Id $Failed $FailedLog $video_id
        $Success++
    } elseif ($res.Success) {
        Write-Yellow "  [!] No output file"
        $StillFailed++
    } elseif ($res.Kind -eq 'ratelimit') {
        Write-Red "  [X] $($res.Message)"
        Stop-RateLimited
    } elseif ($res.Kind -ne 'unavailable') {
        Write-Red "  [X] $($res.Message)"
        $StillFailed++
    } else {
        Write-Red "  [X] $($res.Message)"
        $ar = Invoke-ArchiveDownload -VideoId $video_id -StagingDir $staging
        if ($ar -eq 'ok') { $final = Complete-StagedDownload -StagingDir $staging -OutputDir $OutputDir -Format $Format -Quality $Quality }
        if ($final) {
            Write-Green "  [OK] Recovered: $(Split-Path $final -Leaf)"
            Add-Id $Downloaded $DownloadedLog $video_id
            Add-Id $Recovered $RecoveredLog $video_id
            Remove-Id $Failed $FailedLog $video_id
            $RecoveredCount++
        } elseif ($ar -eq 'notfound') {
            Write-Red "  [X] Permanently failed"
            Add-Id $PermFailed $PermanentlyFailedLog $video_id
            Remove-Id $Failed $FailedLog $video_id
            $NewlyPermanent++
        } else {
            Write-Yellow "  [!] Archive download failed"
            $StillFailed++
        }
    }
    if (-not (Get-ChildItem -LiteralPath $staging -Force -ErrorAction SilentlyContinue)) {
        Remove-Item -LiteralPath $staging -Force -ErrorAction SilentlyContinue
    }

    if ($SleepInterval -gt 0 -and $Current -lt $Total) {
        Start-Sleep -Seconds $SleepInterval
    }
}

Write-Host ""
Write-Green "========================================="
Write-Green "Done"
Write-Green "========================================="
Write-Green "Downloaded: $Success"
Write-Green "Recovered: $RecoveredCount"
Write-Yellow "Still failing: $StillFailed"
Write-Red "Permanently failed: $NewlyPermanent"
Write-Host "Cookies: $(Get-CookieStatus)"
exit 0
