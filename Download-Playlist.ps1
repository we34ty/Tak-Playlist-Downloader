# Download-Playlist.ps1 - Tak Playlist Downloader (Windows)
# ASCII only. Requires TakCommon.ps1 in the same folder.

param(
    [string]$p,
    [string]$o,
    [string]$t,
    [string]$f,
    [string]$q,
    [string]$b,
    [string]$c,
    [switch]$a,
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
    Write-Host "Usage: .\Download-Playlist.ps1 -p URL [-o DIR] [-t SEC] [-f FORMAT] [-q QUALITY] [-b BROWSER] [-a]"
    Write-Host ""
    Write-Host "  -p URL       Playlist URL (saved after first run)"
    Write-Host "  -o DIR       Output directory (default: current)"
    Write-Host "  -t SEC       Delay between downloads (default: 11)"
    Write-Host "  -f FORMAT    $(($AudioFormats + $VideoFormats) -join ', ') (default: mp3)"
    Write-Host "  -q QUALITY   low, mid, high (default: mid)"
    Write-Host "  -b BROWSER   $($ValidBrowsers -join ', ') (default: auto)"
    Write-Host "  -c FILE      Cookies file (default: cookies.txt next to the scripts, if present)"
    Write-Host "  -a           Archive recovery"
}

if ($h) { Show-Help; exit 0 }

# ---------- settings: command line > saved config > defaults ----------
$OutputDir = Resolve-OutputDir $o
$TakDataPath = Get-TakDataPath -OutputDir $OutputDir
$ConfigFile = Join-Path $TakDataPath 'download_config.json'
$saved = Read-TakConfig $ConfigFile

$PlaylistUrl   = if ($PSBoundParameters.ContainsKey('p')) { $p } elseif ($saved) { "$($saved.PlaylistUrl)" } else { '' }
$SleepInterval = if ($PSBoundParameters.ContainsKey('t')) { ConvertTo-IntOrNull $t } elseif ($saved -and $null -ne $saved.SleepInterval) { ConvertTo-IntOrNull $saved.SleepInterval } else { 11 }
$Format        = if ($PSBoundParameters.ContainsKey('f')) { $f } elseif ($saved -and $saved.Format) { "$($saved.Format)" } else { 'mp3' }
$Quality       = if ($PSBoundParameters.ContainsKey('q')) { $q } elseif ($saved -and $saved.Quality) { "$($saved.Quality)" } else { 'mid' }
$Browser       = if ($PSBoundParameters.ContainsKey('b')) { $b } elseif ($saved -and $saved.Browser) { "$($saved.Browser)" } else { 'auto' }
$EnableArchive = if ($PSBoundParameters.ContainsKey('a')) { [bool]$a } elseif ($saved -and $null -ne $saved.EnableArchive) { [bool]$saved.EnableArchive } else { $false }

$Format = $Format.ToLower(); $Quality = $Quality.ToLower(); $Browser = $Browser.ToLower()

if (-not $PlaylistUrl) { Write-Red "ERROR: Playlist URL required (-p)"; exit 1 }
if ($PlaylistUrl -notmatch '^https?://') { Write-Red "ERROR: Invalid playlist URL"; exit 1 }
if ($null -eq $SleepInterval -or $SleepInterval -lt 0) { Write-Red "ERROR: Invalid delay"; exit 1 }
if (@('low', 'mid', 'high') -notcontains $Quality) { Write-Red "ERROR: Invalid quality '$Quality'"; exit 1 }
if (($AudioFormats + $VideoFormats) -notcontains $Format) { Write-Red "ERROR: Unsupported format '$Format'"; exit 1 }
if ($ValidBrowsers -notcontains $Browser) { Write-Yellow "[!] Browser '$Browser' not supported on Windows, using auto"; $Browser = 'auto' }

$PlaylistUrl = $PlaylistUrl -replace '([?&])si=[^&]*&?', '$1' -replace '[?&]$', ''

Save-TakConfig -ConfigFile $ConfigFile -Config @{
    PlaylistUrl = $PlaylistUrl; OutputDir = $OutputDir; SleepInterval = $SleepInterval
    Format = $Format; Quality = $Quality; Browser = $Browser; EnableArchive = $EnableArchive
}

# ---------- tools ----------
$YtDlpExe = Install-YtDlp -ScriptDir $ScriptDir
$FfmpegExe = Install-Ffmpeg -ScriptDir $ScriptDir
Install-Deno -ScriptDir $ScriptDir
$env:PATH = "$ScriptDir;$env:PATH"

# ---------- logs ----------
$DownloadedLog        = Join-Path $TakDataPath 'downloaded_ids.txt'
$FailedLog            = Join-Path $TakDataPath 'failed_ids.txt'
$PermanentlyFailedLog = Join-Path $TakDataPath 'permanently_failed_ids.txt'
$RecoveredLog         = Join-Path $TakDataPath 'recovered_ids.txt'
$VideoIdsFile         = Join-Path $TakDataPath 'playlist_videos.txt'
$StagingRoot          = Join-Path $TakDataPath 'staging'

$Downloaded = Read-IdSet $DownloadedLog
$Failed     = Read-IdSet $FailedLog
$PermFailed = Read-IdSet $PermanentlyFailedLog
$Recovered  = Read-IdSet $RecoveredLog
New-Item -ItemType Directory -Path $StagingRoot -Force | Out-Null

$FormatArgs = Get-FormatArgs -Format $Format -Quality $Quality

Write-Green "========================================="
Write-Green "Tak Playlist Downloader"
Write-Green "========================================="
Write-Host "Output: $OutputDir"
Write-Host "Format: $Format   Quality: $Quality   Delay: ${SleepInterval}s   Archive: $(if ($EnableArchive) { 'on' } else { 'off' })"
Initialize-Cookies -Browser $Browser -CookieFile $c
Write-Host ""

if (-not (Test-Internet)) { Wait-ForInternet }

# ---------- playlist ----------
Write-Blue "Fetching playlist..."
$listArgs = @('--flat-playlist', '--print', '%(id)s', '--extractor-args', 'youtubetab:skip=authcheck', '--', $PlaylistUrl)
$r = Invoke-YtDlpWithCookies -Arguments $listArgs
if ($r.ExitCode -ne 0 -and @(Get-CookieArgs).Count -gt 0) {
    Write-Yellow "  [!] $(Get-ErrorSummary $r.Output)"
    Write-Yellow "  Retrying without cookies"
    $r = Invoke-YtDlp -Arguments $listArgs
}
$VideoIds = @(($r.Output -split "`n") | ForEach-Object { $_.Trim() } | Where-Object { $_ -match '^[A-Za-z0-9_-]{11}$' } | Select-Object -Unique)
if ($VideoIds.Count -eq 0) {
    Write-Red "ERROR: Could not get video IDs"
    Write-Red "  $(Get-ErrorSummary $r.Output)"
    exit 1
}
[System.IO.File]::WriteAllLines($VideoIdsFile, [string[]]$VideoIds)
$Total = $VideoIds.Count

$doneCount = @($VideoIds | Where-Object { $Downloaded.Contains($_) -or $Recovered.Contains($_) }).Count
$permCount = @($VideoIds | Where-Object { $PermFailed.Contains($_) }).Count
$failCount = @($VideoIds | Where-Object { $Failed.Contains($_) }).Count
Write-Host "Videos: $Total   Downloaded: $doneCount   Failed: $failCount   Permanently failed: $permCount"
Write-Host ""

# ---------- main loop ----------
$Processed = 0; $YoutubeSuccess = 0; $ArchiveRecovered = 0; $NewlyFailed = 0; $NewlyPermanent = 0
$SkippedAlready = 0; $SkippedPermanent = 0; $SkippedFailed = 0

foreach ($video_id in $VideoIds) {
    $Processed++
    $tag = "[$Processed/$Total]"

    if ($Downloaded.Contains($video_id) -or $Recovered.Contains($video_id)) {
        Write-Host "$tag SKIP: $video_id (already downloaded)"; $SkippedAlready++; continue
    }
    if ($PermFailed.Contains($video_id)) {
        Write-Host "$tag SKIP: $video_id (permanently failed)"; $SkippedPermanent++; continue
    }
    if (-not $EnableArchive -and $Failed.Contains($video_id)) {
        Write-Host "$tag SKIP: $video_id (failed earlier)"; $SkippedFailed++; continue
    }

    Write-Host ""
    Write-Yellow "$tag $video_id"
    if (-not (Test-Internet)) { Wait-ForInternet }

    $staging = Join-Path $StagingRoot $video_id
    New-Item -ItemType Directory -Path $staging -Force | Out-Null
    $res = Invoke-YouTubeDownload -VideoId $video_id -StagingDir $staging -FormatArgs $FormatArgs
    $final = $null
    if ($res.Success) { $final = Complete-StagedDownload -StagingDir $staging -OutputDir $OutputDir -Format $Format -Quality $Quality }

    if ($final) {
        Write-Green "  [OK] $(Split-Path $final -Leaf)"
        Add-Id $Downloaded $DownloadedLog $video_id
        Remove-Id $Failed $FailedLog $video_id
        $YoutubeSuccess++
    } elseif ($res.Success) {
        Write-Red "  [X] No output file"
        Add-Id $Failed $FailedLog $video_id; $NewlyFailed++
    } else {
        Write-Red "  [X] $($res.Message)"
        if ($res.Kind -eq 'ratelimit') {
            Add-Id $Failed $FailedLog $video_id
            Stop-RateLimited
        } elseif ($res.Kind -eq 'unavailable' -and $EnableArchive) {
            $ar = Invoke-ArchiveDownload -VideoId $video_id -StagingDir $staging
            $final = $null
            if ($ar -eq 'ok') { $final = Complete-StagedDownload -StagingDir $staging -OutputDir $OutputDir -Format $Format -Quality $Quality }
            if ($final) {
                Write-Green "  [OK] Recovered: $(Split-Path $final -Leaf)"
                Add-Id $Downloaded $DownloadedLog $video_id
                Add-Id $Recovered $RecoveredLog $video_id
                Remove-Id $Failed $FailedLog $video_id
                $ArchiveRecovered++
            } elseif ($ar -eq 'notfound') {
                Write-Red "  [X] Permanently failed"
                Add-Id $PermFailed $PermanentlyFailedLog $video_id
                Remove-Id $Failed $FailedLog $video_id
                $NewlyPermanent++
            } else {
                Write-Yellow "  [!] Archive download failed"
                Add-Id $Failed $FailedLog $video_id; $NewlyFailed++
            }
        } else {
            Add-Id $Failed $FailedLog $video_id; $NewlyFailed++
        }
    }
    if (-not (Get-ChildItem -LiteralPath $staging -Force -ErrorAction SilentlyContinue)) {
        Remove-Item -LiteralPath $staging -Force -ErrorAction SilentlyContinue
    }

    if ($SleepInterval -gt 0 -and $Processed -lt $Total) {
        Start-Sleep -Seconds $SleepInterval
    }
}

Write-Host ""
Write-Green "========================================="
Write-Green "Done"
Write-Green "========================================="
Write-Green "Downloaded: $YoutubeSuccess"
if ($EnableArchive) { Write-Green "Recovered: $ArchiveRecovered" }
Write-Host "Skipped: $($SkippedAlready + $SkippedPermanent + $SkippedFailed)"
Write-Yellow "Failed: $NewlyFailed"
if ($EnableArchive) { Write-Red "Permanently failed: $NewlyPermanent" }
Write-Host "Cookies: $(Get-CookieStatus)"
exit 0
