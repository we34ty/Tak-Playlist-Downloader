# Tak-Common.ps1 - shared helpers for Download-Playlist.ps1, Retry-Failed.ps1 and Check-Archive.ps1
# Dot-sourced by the scripts. ASCII only (Windows PowerShell 5.1 reads BOM-less files as ANSI).

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
$OutputEncoding = [System.Text.Encoding]::UTF8
# Make yt-dlp (Python) write UTF-8 when its output is captured
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUTF8 = '1'
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
} catch { }

$TakDataDir = ".TakData"
$UserAgent = 'TakPlaylistDownloader/1.2'
$AudioFormats = @('mp3', 'm4a', 'aac', 'flac', 'wav', 'opus')
$VideoFormats = @('mp4', 'webm', 'mkv', 'avi', 'mov')
$ThumbnailFormats = @('mp3', 'm4a', 'flac', 'opus', 'mp4', 'mkv', 'mov')
# Chromium-based browsers encrypt and lock their cookies on Windows; use Firefox or a cookies file
$ValidBrowsers = @('auto', 'none', 'firefox')
$IgnoredExtensions = @('part', 'ytdl', 'temp', 'tmp', 'jpg', 'jpeg', 'png', 'webp', 'json', 'description', 'vtt', 'srt', 'ass', 'lrc')

function Write-Red     { Write-Host ($args -join ' ') -ForegroundColor Red }
function Write-Green   { Write-Host ($args -join ' ') -ForegroundColor Green }
function Write-Yellow  { Write-Host ($args -join ' ') -ForegroundColor Yellow }
function Write-Blue    { Write-Host ($args -join ' ') -ForegroundColor Cyan }
function Write-Cyan    { Write-Host ($args -join ' ') -ForegroundColor Cyan }

# ---------- downloads with progress ----------
# Progress lines have the form "[DOWNLOAD] name: 45% (12.3/27.4 MB)" - the GUI parses them.

function Get-FileWithProgress {
    param([string]$Url, [string]$OutFile, [string]$Name)
    $req = [System.Net.HttpWebRequest]::Create($Url)
    $req.UserAgent = $UserAgent
    $req.AllowAutoRedirect = $true
    $req.Timeout = 30000
    $req.ReadWriteTimeout = 60000
    $resp = $req.GetResponse()
    try {
        $total = $resp.ContentLength
        $in = $resp.GetResponseStream()
        $out = [System.IO.File]::Create($OutFile)
        try {
            $buf = New-Object byte[] 262144
            $done = [int64]0; $lastPct = -5; $lastTick = [Environment]::TickCount
            $inv = [System.Globalization.CultureInfo]::InvariantCulture
            while (($n = $in.Read($buf, 0, $buf.Length)) -gt 0) {
                $out.Write($buf, 0, $n)
                $done += $n
                if ($total -gt 0) {
                    $pct = [int][math]::Floor($done * 100 / $total)
                    if ($pct -ge $lastPct + 5) {
                        Write-Host ([string]::Format($inv, "[DOWNLOAD] {0}: {1}% ({2:F1}/{3:F1} MB)", $Name, $pct, ($done / 1MB), ($total / 1MB)))
                        $lastPct = $pct
                    }
                } elseif ([Environment]::TickCount - $lastTick -gt 2000) {
                    Write-Host ([string]::Format($inv, "[DOWNLOAD] {0}: {1:F1} MB", $Name, ($done / 1MB)))
                    $lastTick = [Environment]::TickCount
                }
            }
        } finally { $out.Close(); $in.Close() }
        if ($lastPct -lt 100) { Write-Host "[DOWNLOAD] ${Name}: 100%" }
    } finally { $resp.Close() }
}

function Get-RemoteSha256 {
    param([string]$Url, [string]$FileName)
    try {
        $text = (Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 30 -UserAgent $UserAgent).Content
        if ($text -is [byte[]]) { $text = [System.Text.Encoding]::ASCII.GetString($text) }
        foreach ($line in ($text -split "`r?`n")) {
            $parts = $line.Trim() -split '\s+'
            if ($parts.Count -eq 1 -and $parts[0] -match '^[0-9a-fA-F]{64}$') { return $parts[0].ToLower() }
            if ($parts.Count -ge 2 -and $parts[-1].TrimStart('*') -eq $FileName -and $parts[0] -match '^[0-9a-fA-F]{64}$') {
                return $parts[0].ToLower()
            }
        }
    } catch { }
    return $null
}

function Test-Download {
    param([string]$Path, [string]$ExpectedHash, [string]$Name)
    if (-not $ExpectedHash) {
        Write-Yellow "[WARN] No checksum for $Name, not verified"
        return $true
    }
    $actual = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLower()
    if ($actual -ne $ExpectedHash) {
        Write-Red "[ERROR] Checksum mismatch for $Name, file deleted"
        Remove-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
        return $false
    }
    Write-Green "[OK] $Name verified"
    return $true
}

function Install-YtDlp {
    param([string]$ScriptDir)
    $exe = Join-Path $ScriptDir 'yt-dlp.exe'
    if (-not (Test-Path -LiteralPath $exe)) {
        Write-Yellow "[SETUP] Downloading yt-dlp"
        $base = 'https://github.com/yt-dlp/yt-dlp/releases/latest/download'
        $tmp = "$exe.download"
        try { Get-FileWithProgress -Url "$base/yt-dlp.exe" -OutFile $tmp -Name 'yt-dlp' }
        catch { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue; Write-Red "ERROR: Failed to download yt-dlp.exe: $($_.Exception.Message)"; exit 1 }
        $hash = Get-RemoteSha256 -Url "$base/SHA2-256SUMS" -FileName 'yt-dlp.exe'
        if (-not (Test-Download -Path $tmp -ExpectedHash $hash -Name 'yt-dlp.exe')) { exit 1 }
        Move-Item -LiteralPath $tmp -Destination $exe -Force
        Write-Green "[OK] yt-dlp.exe installed"
    } else {
        Write-Blue "[SETUP] Checking for yt-dlp updates..."
        $out = & $exe -U 2>&1 | ForEach-Object { "$_" }
        $last = $out | Where-Object { $_ -match 'Updated|up to date|ERROR' } | Select-Object -Last 1
        if ($last) { Write-Host "  $last" }
    }
    return $exe
}

function Install-Ffmpeg {
    param([string]$ScriptDir)
    $ffmpeg = Join-Path $ScriptDir 'ffmpeg.exe'
    $ffprobe = Join-Path $ScriptDir 'ffprobe.exe'
    if ((Test-Path -LiteralPath $ffmpeg) -and (Test-Path -LiteralPath $ffprobe)) { return $ffmpeg }

    Write-Yellow "[SETUP] Downloading ffmpeg"
    $zipName = 'ffmpeg-release-essentials.zip'
    $url = "https://www.gyan.dev/ffmpeg/builds/$zipName"
    $zip = Join-Path $ScriptDir $zipName
    $extractDir = Join-Path $ScriptDir 'ffmpeg-extract-tmp'
    try {
        Get-FileWithProgress -Url $url -OutFile $zip -Name 'ffmpeg'
        $hash = Get-RemoteSha256 -Url "$url.sha256" -FileName $zipName
        if (-not (Test-Download -Path $zip -ExpectedHash $hash -Name $zipName)) { exit 1 }
        Write-Blue "[SETUP] Extracting ffmpeg..."
        if (Test-Path -LiteralPath $extractDir) { Remove-Item -LiteralPath $extractDir -Recurse -Force }
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [System.IO.Compression.ZipFile]::ExtractToDirectory($zip, $extractDir)
        foreach ($name in @('ffmpeg.exe', 'ffprobe.exe')) {
            $found = Get-ChildItem -LiteralPath $extractDir -Recurse -Filter $name | Select-Object -First 1
            if (-not $found) { throw "$name not found in archive" }
            Move-Item -LiteralPath $found.FullName -Destination (Join-Path $ScriptDir $name) -Force
        }
        Write-Green "[OK] ffmpeg and ffprobe installed"
    } catch {
        Write-Red "ERROR: Failed to download or extract ffmpeg: $($_.Exception.Message)"
        exit 1
    } finally {
        Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
        if (Test-Path -LiteralPath $extractDir) { Remove-Item -LiteralPath $extractDir -Recurse -Force -ErrorAction SilentlyContinue }
    }
    return $ffmpeg
}

function Install-Deno {
    # yt-dlp needs a JavaScript runtime for YouTube. Best effort - never fatal.
    param([string]$ScriptDir)
    if (Get-Command deno -ErrorAction SilentlyContinue) { return }
    if (Test-Path -LiteralPath (Join-Path $ScriptDir 'deno.exe')) { return }
    if (-not [Environment]::Is64BitOperatingSystem) { return }
    Write-Yellow "[SETUP] Downloading deno"
    $zipName = 'deno-x86_64-pc-windows-msvc.zip'
    $url = "https://github.com/denoland/deno/releases/latest/download/$zipName"
    $zip = Join-Path $ScriptDir $zipName
    try {
        Get-FileWithProgress -Url $url -OutFile $zip -Name 'deno'
        $hash = Get-RemoteSha256 -Url "$url.sha256sum" -FileName $zipName
        if (-not (Test-Download -Path $zip -ExpectedHash $hash -Name $zipName)) { return }
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [System.IO.Compression.ZipFile]::ExtractToDirectory($zip, $ScriptDir)
        Write-Green "[OK] Deno installed"
    } catch {
        Write-Yellow "[WARN] Deno install failed: $($_.Exception.Message)"
    } finally {
        Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
    }
}

# ---------- paths and config ----------

function Resolve-OutputDir {
    param([string]$Dir)
    if (-not $Dir) { $Dir = (Get-Location).Path }
    $Dir = $Dir -replace '/', '\'
    if (-not (Test-Path -LiteralPath $Dir)) {
        Write-Yellow "Directory does not exist, creating: $Dir"
        New-Item -ItemType Directory -Path $Dir -Force | Out-Null
    }
    return (Resolve-Path -LiteralPath $Dir).ProviderPath
}

function Get-TakDataPath {
    param([string]$OutputDir)
    $path = Join-Path $OutputDir $TakDataDir
    if (-not (Test-Path -LiteralPath $path)) {
        $item = New-Item -ItemType Directory -Path $path -Force
        try { $item.Attributes = $item.Attributes -bor [System.IO.FileAttributes]::Hidden } catch { }
    }
    return $path
}

function Read-TakConfig {
    param([string]$ConfigFile)
    if (-not (Test-Path -LiteralPath $ConfigFile)) { return $null }
    try { return (Get-Content -LiteralPath $ConfigFile -Raw -Encoding UTF8 | ConvertFrom-Json) }
    catch { Write-Yellow "Could not parse saved configuration, using defaults"; return $null }
}

function Save-TakConfig {
    param([string]$ConfigFile, [hashtable]$Config)
    $Config['LastUpdated'] = (Get-Date -Format "yyyy-MM-dd HH:mm:ss")
    [System.IO.File]::WriteAllText($ConfigFile, ($Config | ConvertTo-Json), (New-Object System.Text.UTF8Encoding($false)))
}

function ConvertTo-IntOrNull {
    param($Value)
    if ($null -eq $Value) { return $null }
    $n = 0
    if ([int]::TryParse("$Value", [ref]$n)) { return $n }
    return $null
}

# ---------- id logs ----------

function Read-IdSet {
    param([string]$Path)
    $set = New-Object 'System.Collections.Generic.HashSet[string]'
    if (-not (Test-Path -LiteralPath $Path)) { New-Item -ItemType File -Path $Path -Force | Out-Null }
    foreach ($line in [System.IO.File]::ReadAllLines($Path)) {
        $id = $line.Trim()
        if ($id) { [void]$set.Add($id) }
    }
    return ,$set
}

function Add-Id {
    param($Set, [string]$Path, [string]$Id)
    if ($Set.Add($Id)) { [System.IO.File]::AppendAllText($Path, "$Id`r`n") }
}

function Remove-Id {
    param($Set, [string]$Path, [string]$Id)
    if ($Set.Remove($Id)) { [System.IO.File]::WriteAllLines($Path, [string[]]@($Set)) }
}

# ---------- network ----------

function Test-Internet {
    foreach ($url in @('https://www.youtube.com/generate_204', 'https://www.google.com/generate_204', 'https://1.1.1.1')) {
        try {
            $req = [System.Net.WebRequest]::Create($url)
            $req.Method = 'HEAD'
            $req.Timeout = 5000
            $req.GetResponse().Close()
            return $true
        } catch {
            # An HTTP error response (4xx/5xx) still means we are online
            $ex = $_.Exception
            while ($ex) {
                if ($ex -is [System.Net.WebException] -and $ex.Response) { return $true }
                $ex = $ex.InnerException
            }
        }
    }
    return $false
}

function Wait-ForInternet {
    param([int]$MaxWait = 3600)
    $elapsed = 0
    Write-Yellow "[!] No internet connection, waiting..."
    while (-not (Test-Internet)) {
        Start-Sleep -Seconds 30
        $elapsed += 30
        if ($MaxWait -gt 0 -and $elapsed -ge $MaxWait) {
            Write-Red "No internet connection. Exiting."
            exit 1
        }
    }
    Write-Green "[OK] Back online"
    Start-Sleep -Seconds 5
}

# ---------- browser cookies ----------
# 'auto' tries every installed browser in order; a browser whose cookies can't be read is
# dropped once (with a single warning) and the run continues with the next one / without cookies.

$script:CookieCandidates = @()
$script:CookieIndex = 0

function Find-InstalledBrowsers {
    $list = @()
    if (Test-Path -LiteralPath (Join-Path $env:APPDATA 'Mozilla\Firefox\Profiles')) { $list += [pscustomobject]@{ Name = 'firefox'; Spec = 'firefox' } }
    return $list
}

function Test-CookieFile {
    # Returns 'missing', 'invalid', 'loggedin' or 'anonymous'. Fixes line endings for Windows.
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return 'missing' }
    $text = [System.IO.File]::ReadAllText($Path)
    if ($text -notmatch '^\s*# (Netscape )?HTTP Cookie File') { return 'invalid' }
    if ($text -match "[^\r]`n") {
        [System.IO.File]::WriteAllText($Path, ($text -replace "`r?`n", "`r`n"), (New-Object System.Text.UTF8Encoding($false)))
    }
    foreach ($line in ($text -split "`r?`n")) {
        $p = $line.Split("`t")
        if ($p.Count -ge 7 -and $p[0] -match 'youtube\.com$' -and @('LOGIN_INFO', 'SAPISID', '__Secure-3PAPISID') -contains $p[5]) {
            return 'loggedin'
        }
    }
    return 'anonymous'
}

function Initialize-Cookies {
    # Priority: -c FILE, then cookies.txt next to the scripts, then browser cookies. 'none' disables all.
    param([string]$Browser, [string]$CookieFile)
    $script:CookieIndex = 0
    $script:CookieFile = $null
    $script:CookieLoggedIn = $false
    if ($Browser -ne 'none') {
        $file = if ($CookieFile) { $CookieFile } else { Join-Path $ScriptDir 'cookies.txt' }
        $file = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($file)
        if ($CookieFile -or (Test-Path -LiteralPath $file)) {
            switch (Test-CookieFile $file) {
                'missing' { Write-Yellow "[!] Cookies file not found: $file" }
                'invalid' { Write-Yellow "[!] Not a Netscape cookies file: $file" }
                'loggedin' {
                    $script:CookieFile = $file; $script:CookieCandidates = @(); $script:CookieLoggedIn = $true
                    Write-Host "Cookies: file $file"
                    return
                }
                default {
                    $script:CookieFile = $file; $script:CookieCandidates = @()
                    Write-Host "Cookies: file $file"
                    Write-Yellow "[!] Cookies file is not logged in to YouTube"
                    return
                }
            }
        }
    }
    switch ($Browser) {
        'none' { $script:CookieCandidates = @() }
        'auto' { $script:CookieCandidates = @(Find-InstalledBrowsers) }
        default { $script:CookieCandidates = @([pscustomobject]@{ Name = $Browser; Spec = $Browser }) }
    }
    $script:CookieLoggedIn = $false
    if ($script:CookieCandidates.Count -eq 0) { Write-Host "Cookies: none"; return }

    # Pick the first browser that is logged in to YouTube; otherwise the first readable one
    Write-Host "Checking browser cookies..."
    $chosen = $null; $fallback = $null
    foreach ($c in $script:CookieCandidates) {
        $state = Test-BrowserLogin $c
        switch ($state) {
            'loggedin'  { Write-Host "  $($c.Name): logged in" }
            'anonymous' { Write-Host "  $($c.Name): not logged in" }
            default     { Write-Host "  $($c.Name): can't read cookies" }
        }
        if ($state -eq 'loggedin') { $chosen = $c; break }
        if ($state -eq 'anonymous' -and -not $fallback) { $fallback = $c }
    }
    if ($chosen) { $script:CookieLoggedIn = $true } else { $chosen = $fallback }
    if ($chosen) { $script:CookieCandidates = @($chosen); Write-Host "Cookies: $($chosen.Name)" }
    else { $script:CookieCandidates = @(); Write-Host "Cookies: none" }
    if (-not $script:CookieLoggedIn) { Write-Yellow "[!] No browser is logged in to YouTube" }
}

function Test-BrowserLogin {
    # Exports the browser's cookies with yt-dlp and looks for YouTube login cookies.
    # Returns 'loggedin', 'anonymous' or 'error'. The exported file is deleted right away.
    param($Candidate)
    $tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("tak-" + [guid]::NewGuid().ToString('N') + ".txt")
    try {
        $r = Invoke-YtDlp -Arguments @('--cookies-from-browser', $Candidate.Spec, '--cookies', $tmp,
            '--skip-download', '--flat-playlist', '--playlist-items', '1', '--no-warnings',
            '--', 'https://www.youtube.com/feed/history')
        if ((Get-ErrorKind $r.Output) -eq 'cookies' -or -not (Test-Path -LiteralPath $tmp)) { return 'error' }
        foreach ($line in [System.IO.File]::ReadAllLines($tmp)) {
            $p = $line.Split("`t")
            if ($p.Count -ge 7 -and $p[0] -match 'youtube\.com$' -and @('LOGIN_INFO', 'SAPISID', '__Secure-3PAPISID') -contains $p[5]) {
                return 'loggedin'
            }
        }
        return 'anonymous'
    } finally {
        Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
    }
}

function Get-CookieArgs {
    # yt-dlp reads the file and writes refreshed cookies back into it
    if ($script:CookieFile) { return @('--cookies', $script:CookieFile) }
    if ($script:CookieIndex -lt $script:CookieCandidates.Count) {
        return @('--cookies-from-browser', $script:CookieCandidates[$script:CookieIndex].Spec)
    }
    return @()
}

function Get-CookieStatus {
    if ($script:CookieFile) { return 'file' }
    if ($script:CookieIndex -lt $script:CookieCandidates.Count) { return "$($script:CookieCandidates[$script:CookieIndex].Name)" }
    return 'none'
}

function Skip-CookieCandidate {
    param([string]$Reason)
    $c = $script:CookieCandidates[$script:CookieIndex]
    Write-Yellow "[!] Can't read $($c.Name) cookies: $Reason"
    $script:CookieIndex++
    if ($script:CookieIndex -lt $script:CookieCandidates.Count) { Write-Yellow "    Using $($script:CookieCandidates[$script:CookieIndex].Name)" }
    else { Write-Yellow "    Continuing without cookies" }
}

# ---------- yt-dlp invocation and error classification ----------

function Get-FormatArgs {
    param([string]$Format, [string]$Quality)
    $a = @()
    if ($AudioFormats -contains $Format) {
        $q = switch ($Quality) { 'low' { '5' } 'high' { '0' } default { '2' } }
        $a += '-f', 'bestaudio/best', '-x', '--audio-format', $Format, '--audio-quality', $q
    } else {
        switch ($Quality) {
            'low'  { $a += '-f', 'worstvideo+worstaudio/worst' }
            'high' { $a += '-f', 'bestvideo+bestaudio/best' }
            default { $a += '-f', 'bestvideo[height<=480]+bestaudio/best[height<=480]/best' }
        }
        if ($Format -eq 'mp4')  { $a += '-S', 'ext:mp4:m4a' }
        if ($Format -eq 'webm') { $a += '-S', 'ext:webm:webm' }
        $a += '--merge-output-format', $Format
    }
    if ($ThumbnailFormats -contains $Format) { $a += '--embed-thumbnail' }
    $a += '--add-metadata'
    return ,$a
}

function Invoke-YtDlp {
    param([string[]]$Arguments)
    $lines = & $script:YtDlpExe @Arguments 2>&1 | ForEach-Object { "$_" }
    return @{ ExitCode = $LASTEXITCODE; Output = ($lines -join "`n") }
}

function Get-ErrorKind {
    # 'unavailable' = the video itself is gone; 'ratelimit'; 'cookies' = cookies could not be read; 'other'
    param([string]$Output)
    if ($Output -match '(?i)HTTP Error 429|rate.?limit|confirm you.?re not a bot|too many requests') { return 'ratelimit' }
    if ($Output -match '(?i)could not (copy|find|open|load).{0,60}cookie|failed to (decrypt|load cookies)|cookies? database|app.?bound|extracting cookies from .{0,30} failed') { return 'cookies' }
    if ($Output -match '(?i)video unavailable|this video (has been|is) (removed|no longer available|unavailable|private)|private video|account associated with this video has been terminated|removed by the uploader|copyright (claim|grounds)|violating youtube|does not exist|video is not available') {
        return 'unavailable'
    }
    return 'other'
}

function Get-ErrorSummary {
    param([string]$Output)
    $err = ($Output -split "`n") | Where-Object { $_ -match '^ERROR:' } | Select-Object -Last 1
    if (-not $err) { $err = ($Output -split "`n") | Where-Object { $_.Trim() } | Select-Object -Last 1 }
    if ($err -and $err.Length -gt 200) { $err = $err.Substring(0, 200) + '...' }
    return $err
}

function Invoke-YtDlpWithCookies {
    # Runs yt-dlp with the active browser's cookies; drops browsers whose cookies can't be read.
    param([string[]]$Arguments)
    while ($true) {
        $r = Invoke-YtDlp -Arguments (@(Get-CookieArgs) + $Arguments)
        if ($r.ExitCode -eq 0) { return $r }
        if ($script:CookieIndex -lt $script:CookieCandidates.Count -and (Get-ErrorKind $r.Output) -eq 'cookies') {
            Skip-CookieCandidate (Get-ErrorSummary $r.Output)
            continue
        }
        return $r
    }
}

function Invoke-YouTubeDownloadOnce {
    # Downloads one video into $StagingDir. Returns @{ Success; Kind; Message }
    param([string]$VideoId, [string]$StagingDir, [string[]]$FormatArgs)
    $common = @('--no-playlist', '--no-progress', '--newline', '--ffmpeg-location', $script:FfmpegExe,
                '--extractor-args', 'youtubetab:skip=authcheck', '--trim-filenames', '150',
                '--continue', '--no-overwrites',
                '-o', (Join-Path $StagingDir '%(uploader,channel|Unknown)s - %(title)s.%(ext)s'))
    $r = Invoke-YtDlpWithCookies -Arguments ($common + $FormatArgs + @('--', "https://www.youtube.com/watch?v=$VideoId"))
    if ($r.ExitCode -eq 0) { return @{ Success = $true; Kind = 'ok'; Message = '' } }
    return @{ Success = $false; Kind = (Get-ErrorKind $r.Output); Message = (Get-ErrorSummary $r.Output) }
}

function Invoke-YouTubeDownload {
    # Same as Invoke-YouTubeDownloadOnce, but waits and retries the same video when YouTube blocks requests
    param([string]$VideoId, [string]$StagingDir, [string[]]$FormatArgs)
    $waits = @(120, 300, 600)
    for ($i = 0; ; $i++) {
        $res = Invoke-YouTubeDownloadOnce -VideoId $VideoId -StagingDir $StagingDir -FormatArgs $FormatArgs
        if ($res.Success -or $res.Kind -ne 'ratelimit' -or $i -ge $waits.Count) { return $res }
        Write-Yellow "  [!] Blocked by YouTube, retrying in $($waits[$i] / 60) min"
        Start-Sleep -Seconds $waits[$i]
    }
}

function Stop-RateLimited {
    Write-Red "YouTube is still blocking requests. Stopped, run again later."
    if (-not $script:CookieLoggedIn) { Write-Yellow "Logging in to YouTube in Firefox, or using a cookies file (-c), usually helps." }
    exit 3
}

# ---------- archive aggregator ----------

function Get-ArchiveInfo {
    # Returns @{ Status = 'found'|'onyoutube'|'metaonly'|'notfound'|'error'; Links; Error }
    # Links = full videos first, then audio-only streams: @{ Url; Kind = 'video'|'audio'; Source }
    # Metadata pages, thumbnails and video-only streams are ignored.
    param([string]$VideoId)
    $info = @{ Status = 'error'; Links = @(); Error = '' }
    try {
        $response = Invoke-RestMethod -Uri "https://findyoutubevideo.thetechrobo.ca/api/v5/$VideoId" -TimeoutSec 60 -UserAgent $UserAgent
    } catch {
        $info.Error = $_.Exception.Message
        return $info
    }
    if ($null -eq $response) { $info.Error = 'empty response'; return $info }
    if ($response.status -eq 'bad.id') { $info.Status = 'notfound'; $info.Error = 'invalid video id'; return $info }

    $video = @(); $audio = @(); $seen = @{}; $onYouTube = $false; $meta = $false
    foreach ($key in @($response.keys)) {
        if ($key.archived -ne $true) { continue }
        if ($key.classname -eq 'YouTube') { $onYouTube = $true; continue }
        foreach ($link in @($key.available)) {
            $u = "$($link.url)"
            if ($u -notmatch '^https?://[^\s]+$' -or $seen.ContainsKey($u)) { continue }
            $seen[$u] = $true
            $c = $link.contains
            if ($c -and $c.video -eq $true) { $video += [pscustomobject]@{ Url = $u; Kind = 'video'; Source = "$($key.name)" } }
            elseif ($c -and $c.standalone_audio -eq $true) { $audio += [pscustomobject]@{ Url = $u; Kind = 'audio'; Source = "$($key.name)" } }
            else { $meta = $true }
        }
    }
    $info.Links = @($video + $audio)
    $info.Status = if ($info.Links.Count -gt 0) { 'found' }
                   elseif ($onYouTube) { 'onyoutube' }
                   elseif ($meta -or ($response.verdict -and $response.verdict.metaonly -eq $true)) { 'metaonly' }
                   else { 'notfound' }
    return $info
}

function Search-Archive {
    # Returns @{ Status = 'found'|'notfound'|'error'; Urls }. Audio-only copies are used for audio formats only.
    param([string]$VideoId)
    Write-Blue "  -> Searching archives..."
    $info = Get-ArchiveInfo -VideoId $VideoId
    $audioOk = $AudioFormats -contains $Format
    $links = @($info.Links | Where-Object { $_.Kind -eq 'video' -or $audioOk })
    if ($links.Count -gt 0) {
        Write-Green "     Found $($links.Count) copies"
        return @{ Status = 'found'; Urls = @($links | ForEach-Object { $_.Url }) }
    }
    switch ($info.Status) {
        'error'     { Write-Yellow "     [!] Archive lookup failed: $($info.Error)"; return @{ Status = 'error'; Urls = @() } }
        'onyoutube' { Write-Yellow "     Still on YouTube, not archived"; return @{ Status = 'error'; Urls = @() } }
        'found'     { Write-Yellow "     Only audio archived"; return @{ Status = 'notfound'; Urls = @() } }
        'metaonly'  { Write-Yellow "     Metadata only"; return @{ Status = 'notfound'; Urls = @() } }
        default     { Write-Yellow "     Not archived"; return @{ Status = 'notfound'; Urls = @() } }
    }
}

function Invoke-ArchiveDownload {
    # Returns 'ok' | 'notfound' | 'error'
    param([string]$VideoId, [string]$StagingDir)
    $search = Search-Archive -VideoId $VideoId
    if ($search.Status -ne 'found') { return $search.Status }
    foreach ($u in $search.Urls) {
        Write-Blue "     -> Downloading from $(([Uri]$u).Host)..."
        $r = Invoke-YtDlp -Arguments @('--no-playlist', '--no-progress', '--ffmpeg-location', $script:FfmpegExe,
            '--trim-filenames', '150', '-o', (Join-Path $StagingDir "%(uploader,channel|Unknown)s - %(title|$VideoId)s.%(ext)s"),
            '--', $u)
        if ($r.ExitCode -eq 0 -and (Get-StagedMedia -StagingDir $StagingDir -Format '')) { return 'ok' }
        Write-Yellow "     [X] $(Get-ErrorSummary $r.Output)"
    }
    return 'error'
}

# ---------- finalize: convert if needed, move with Windows-style (n) naming ----------

function Get-UniquePath {
    param([string]$Dir, [string]$Base, [string]$Ext)
    $candidate = Join-Path $Dir "$Base.$Ext"
    $n = 1
    while (Test-Path -LiteralPath $candidate) {
        $candidate = Join-Path $Dir "$Base ($n).$Ext"
        $n++
    }
    return $candidate
}

function Get-StagedMedia {
    param([string]$StagingDir, [string]$Format)
    if (-not (Test-Path -LiteralPath $StagingDir)) { return $null }
    $files = Get-ChildItem -LiteralPath $StagingDir -File | Where-Object {
        $IgnoredExtensions -notcontains $_.Extension.TrimStart('.').ToLower() -and $_.Length -gt 0
    }
    if (-not $files) { return $null }
    $match = $files | Where-Object { $_.Extension.TrimStart('.').ToLower() -eq $Format } | Select-Object -First 1
    if ($match) { return $match }
    return ($files | Sort-Object Length -Descending | Select-Object -First 1)
}

function Get-FfmpegArgs {
    param([string]$Format, [string]$Quality)
    $abr = switch ($Quality) { 'low' { '96k' } 'high' { '320k' } default { '192k' } }
    $crf = switch ($Quality) { 'low' { '28' } 'high' { '18' } default { '23' } }
    switch ($Format) {
        'mp3'  { return @('-vn', '-c:a', 'libmp3lame', '-b:a', $abr) }
        'm4a'  { return @('-vn', '-c:a', 'aac', '-b:a', $abr) }
        'aac'  { return @('-vn', '-c:a', 'aac', '-b:a', $abr) }
        'opus' { $o = switch ($Quality) { 'low' { '64k' } 'high' { '192k' } default { '128k' } }; return @('-vn', '-c:a', 'libopus', '-b:a', $o) }
        'flac' { return @('-vn', '-c:a', 'flac') }
        'wav'  { return @('-vn', '-c:a', 'pcm_s16le') }
        'webm' { $vc = switch ($Quality) { 'low' { '40' } 'high' { '24' } default { '32' } }
                 return @('-c:v', 'libvpx-vp9', '-crf', $vc, '-b:v', '0', '-c:a', 'libopus', '-b:a', '128k') }
        'avi'  { return @('-c:v', 'libx264', '-crf', $crf, '-c:a', 'libmp3lame', '-b:a', $abr) }
        default { return @('-c:v', 'libx264', '-crf', $crf, '-preset', 'medium', '-c:a', 'aac', '-b:a', $abr) }
    }
}

function Complete-StagedDownload {
    # Moves (or converts) the staged file into the output folder. Returns final path or $null.
    param([string]$StagingDir, [string]$OutputDir, [string]$Format, [string]$Quality)
    $file = Get-StagedMedia -StagingDir $StagingDir -Format $Format
    if (-not $file) { return $null }
    $ext = $file.Extension.TrimStart('.').ToLower()
    $target = Get-UniquePath -Dir $OutputDir -Base $file.BaseName -Ext $Format

    if ($ext -eq $Format) {
        Move-Item -LiteralPath $file.FullName -Destination $target
    } else {
        Write-Blue "  -> Converting $ext to $Format..."
        $ffArgs = @('-nostdin', '-hide_banner', '-loglevel', 'error', '-i', $file.FullName, '-map_metadata', '0') +
                  (Get-FfmpegArgs -Format $Format -Quality $Quality) + @($target)
        & $script:FfmpegExe @ffArgs 2>&1 | Out-Null
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $target) -or (Get-Item -LiteralPath $target).Length -eq 0) {
            Remove-Item -LiteralPath $target -Force -ErrorAction SilentlyContinue
            Write-Red "  [X] Conversion to $Format failed"
            return $null
        }
    }
    Remove-Item -LiteralPath $StagingDir -Recurse -Force -ErrorAction SilentlyContinue
    return $target
}
