# TakCommon.ps1 - shared helpers for Download-Playlist.ps1 and Retry-Failed.ps1
# Dot-sourced by both scripts. ASCII only (Windows PowerShell 5.1 reads BOM-less files as ANSI).

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'   # Invoke-WebRequest is extremely slow with the progress bar
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
} catch { }

$TakDataDir = ".TakData"
$AudioFormats = @('mp3', 'm4a', 'aac', 'flac', 'wav', 'opus')
$VideoFormats = @('mp4', 'webm', 'mkv', 'avi', 'mov')
$ThumbnailFormats = @('mp3', 'm4a', 'flac', 'opus', 'mp4', 'mkv', 'mov')
$ValidBrowsers = @('none', 'firefox', 'chrome', 'chromium', 'brave', 'edge', 'opera', 'vivaldi', 'safari')
$IgnoredExtensions = @('part', 'ytdl', 'temp', 'tmp', 'jpg', 'jpeg', 'png', 'webp', 'json', 'description', 'vtt', 'srt', 'ass', 'lrc')

function Write-Red     { Write-Host ($args -join ' ') -ForegroundColor Red }
function Write-Green   { Write-Host ($args -join ' ') -ForegroundColor Green }
function Write-Yellow  { Write-Host ($args -join ' ') -ForegroundColor Yellow }
function Write-Blue    { Write-Host ($args -join ' ') -ForegroundColor Cyan }
function Write-Cyan    { Write-Host ($args -join ' ') -ForegroundColor Cyan }
function Write-Magenta { Write-Host ($args -join ' ') -ForegroundColor Magenta }

# ---------- tool installation ----------

function Get-RemoteSha256 {
    param([string]$Url, [string]$FileName)
    try {
        $text = (Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 30).Content
        if ($text -is [byte[]]) { $text = [System.Text.Encoding]::ASCII.GetString($text) }
        foreach ($line in ($text -split "`r?`n")) {
            $line = $line.Trim()
            if (-not $line) { continue }
            $parts = $line -split '\s+'
            if ($parts.Count -eq 1 -and $parts[0] -match '^[0-9a-fA-F]{64}$') { return $parts[0].ToLower() }
            if ($parts.Count -ge 2 -and ($parts[-1].TrimStart('*') -eq $FileName) -and $parts[0] -match '^[0-9a-fA-F]{64}$') {
                return $parts[0].ToLower()
            }
        }
    } catch { }
    return $null
}

function Test-Download {
    # Returns $true if the file matches the expected hash, or if no hash could be fetched (warns).
    param([string]$Path, [string]$ExpectedHash, [string]$Name)
    if (-not $ExpectedHash) {
        Write-Yellow "[WARN] Could not fetch checksum for $Name - skipping verification"
        return $true
    }
    $actual = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLower()
    if ($actual -ne $ExpectedHash) {
        Write-Red "[ERROR] Checksum mismatch for $Name - the download was deleted"
        Remove-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
        return $false
    }
    Write-Green "[OK] $Name checksum verified"
    return $true
}

function Install-YtDlp {
    param([string]$ScriptDir)
    $exe = Join-Path $ScriptDir 'yt-dlp.exe'
    if (-not (Test-Path -LiteralPath $exe)) {
        Write-Yellow "[!] yt-dlp.exe not found. Downloading latest release..."
        $base = 'https://github.com/yt-dlp/yt-dlp/releases/latest/download'
        $tmp = "$exe.download"
        try {
            Invoke-WebRequest -Uri "$base/yt-dlp.exe" -OutFile $tmp -UseBasicParsing
        } catch {
            Write-Red "ERROR: Failed to download yt-dlp.exe: $($_.Exception.Message)"
            exit 1
        }
        $hash = Get-RemoteSha256 -Url "$base/SHA2-256SUMS" -FileName 'yt-dlp.exe'
        if (-not (Test-Download -Path $tmp -ExpectedHash $hash -Name 'yt-dlp.exe')) { exit 1 }
        Move-Item -LiteralPath $tmp -Destination $exe -Force
        Write-Green "[OK] yt-dlp.exe installed"
    } else {
        # YouTube changes often; an outdated yt-dlp is the #1 cause of failed downloads.
        Write-Blue "Checking for yt-dlp updates..."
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

    Write-Yellow "[!] ffmpeg/ffprobe not found. Downloading static Windows build..."
    $zipName = 'ffmpeg-release-essentials.zip'
    $url = "https://www.gyan.dev/ffmpeg/builds/$zipName"
    $zip = Join-Path $ScriptDir $zipName
    $extractDir = Join-Path $ScriptDir 'ffmpeg-extract-tmp'
    try {
        Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
        $hash = Get-RemoteSha256 -Url "$url.sha256" -FileName $zipName
        if (-not (Test-Download -Path $zip -ExpectedHash $hash -Name $zipName)) { exit 1 }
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
    $deno = Join-Path $ScriptDir 'deno.exe'
    if (Test-Path -LiteralPath $deno) { return }
    if (-not [Environment]::Is64BitOperatingSystem) { return }
    Write-Yellow "[!] Deno (JavaScript runtime used by yt-dlp) not found. Downloading..."
    $zipName = 'deno-x86_64-pc-windows-msvc.zip'
    $url = "https://github.com/denoland/deno/releases/latest/download/$zipName"
    $zip = Join-Path $ScriptDir $zipName
    try {
        Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
        $hash = Get-RemoteSha256 -Url "$url.sha256sum" -FileName $zipName
        if (-not (Test-Download -Path $zip -ExpectedHash $hash -Name $zipName)) { return }
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [System.IO.Compression.ZipFile]::ExtractToDirectory($zip, $ScriptDir)
        Write-Green "[OK] Deno installed"
    } catch {
        Write-Yellow "[WARN] Could not install Deno: $($_.Exception.Message). Some YouTube videos may fail."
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
    $json = $Config | ConvertTo-Json
    [System.IO.File]::WriteAllText($ConfigFile, $json, (New-Object System.Text.UTF8Encoding($false)))
}

function ConvertTo-IntOrNull {
    param($Value)
    if ($null -eq $Value) { return $null }
    $n = 0
    if ([int]::TryParse("$Value", [ref]$n)) { return $n }
    return $null
}

# ---------- id logs (in-memory sets, written through to disk) ----------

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
    if ($Set.Remove($Id)) {
        [System.IO.File]::WriteAllLines($Path, [string[]]@($Set))
    }
}

# ---------- network ----------

function Test-Internet {
    foreach ($url in @('https://www.youtube.com/generate_204', 'https://www.google.com/generate_204', 'https://1.1.1.1')) {
        try {
            $req = [System.Net.WebRequest]::Create($url)
            $req.Method = 'HEAD'
            $req.Timeout = 5000
            $resp = $req.GetResponse()
            $resp.Close()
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
    Write-Yellow "[!] No internet connection detected. Waiting for connection to resume..."
    while (-not (Test-Internet)) {
        Start-Sleep -Seconds 30
        $elapsed += 30
        if ($MaxWait -gt 0 -and $elapsed -ge $MaxWait) {
            Write-Red "No internet connection after $([int]($MaxWait / 60)) minutes. Exiting."
            exit 1
        }
        Write-Blue "  Still waiting... ($elapsed s elapsed)"
    }
    Write-Green "[OK] Internet connection restored. Resuming."
    Start-Sleep -Seconds 5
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
    # Runs yt-dlp, returns @{ ExitCode; Output }
    param([string[]]$Arguments)
    $lines = & $script:YtDlpExe @Arguments 2>&1 | ForEach-Object { "$_" }
    return @{ ExitCode = $LASTEXITCODE; Output = ($lines -join "`n") }
}

function Get-ErrorKind {
    # 'unavailable' = the video itself is gone; 'ratelimit'; 'cookies'; 'other' (transient / unknown)
    param([string]$Output)
    if ($Output -match '(?i)HTTP Error 429|rate.?limit|confirm you.?re not a bot|too many requests') { return 'ratelimit' }
    if ($Output -match '(?i)cookie|could not copy .* database|failed to decrypt') { return 'cookies' }
    if ($Output -match '(?i)video unavailable|this video (has been|is) (removed|no longer available|unavailable|private)|private video|account associated with this video has been terminated|removed by the uploader|copyright (claim|grounds)|violating youtube|does not exist|video is not available|this video has been removed') {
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

function Invoke-YouTubeDownload {
    # Downloads one video into $StagingDir. Returns @{ Success; Kind; Message }
    param([string]$VideoId, [string]$StagingDir, [string]$Browser, [string[]]$FormatArgs)
    $common = @('--no-playlist', '--no-progress', '--newline', '--ffmpeg-location', $script:FfmpegExe,
                '--extractor-args', 'youtubetab:skip=authcheck', '--trim-filenames', '150',
                '--continue', '--no-overwrites',
                '-o', (Join-Path $StagingDir '%(uploader,channel|Unknown)s - %(title)s.%(ext)s'))
    $url = "https://www.youtube.com/watch?v=$VideoId"
    $attempts = @()
    if ($Browser -and $Browser -ne 'none') { $attempts += ,@('--cookies-from-browser', $Browser) }
    $attempts += ,@()

    $result = $null
    foreach ($cookieArgs in $attempts) {
        $result = Invoke-YtDlp -Arguments ($cookieArgs + $common + $FormatArgs + @('--', $url))
        if ($result.ExitCode -eq 0) { return @{ Success = $true; Kind = 'ok'; Message = '' } }
        $kind = Get-ErrorKind $result.Output
        # Only retry without cookies when the cookies themselves were the problem
        if ($kind -ne 'cookies') { break }
        Write-Yellow "  [!] Browser cookies could not be used - retrying without cookies"
    }
    return @{ Success = $false; Kind = (Get-ErrorKind $result.Output); Message = (Get-ErrorSummary $result.Output) }
}

# ---------- archive aggregator ----------

function Search-Archive {
    # Returns @{ Status = 'found'|'notfound'|'error'; Urls = @() }
    param([string]$VideoId)
    $apiUrl = "https://findyoutubevideo.thetechrobo.ca/api/v5/$VideoId"
    Write-Blue "  -> Querying archive aggregator..."
    try {
        $response = Invoke-RestMethod -Uri $apiUrl -TimeoutSec 60 -UserAgent 'TakPlaylistDownloader/1.1'
    } catch {
        Write-Yellow "     [!] Aggregator unavailable: $($_.Exception.Message)"
        return @{ Status = 'error'; Urls = @() }
    }
    if ($null -eq $response) { return @{ Status = 'error'; Urls = @() } }
    if ($response.status -eq 'bad.id') { return @{ Status = 'notfound'; Urls = @() } }
    if (-not ($response.verdict -and $response.verdict.video -eq $true)) {
        Write-Yellow "     [X] No full video found in any archive"
        return @{ Status = 'notfound'; Urls = @() }
    }
    $urls = @()
    foreach ($key in @($response.keys)) {
        if ($key.archived -ne $true) { continue }
        foreach ($avail in @($key.available)) {
            $u = "$($avail.url)"
            # Only accept plain http(s) URLs from the third-party API
            if ($u -match '^https?://[^\s]+$' -and $urls -notcontains $u) { $urls += $u }
        }
    }
    if ($urls.Count -eq 0) {
        Write-Yellow "     [X] Archive verdict positive but no download URL returned"
        return @{ Status = 'notfound'; Urls = @() }
    }
    Write-Green "     [OK] Found in $($urls.Count) archive location(s)"
    return @{ Status = 'found'; Urls = $urls }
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
    switch ($Format) {
        'mp3'  { return @('-vn', '-c:a', 'libmp3lame', '-b:a', $abr) }
        'm4a'  { return @('-vn', '-c:a', 'aac', '-b:a', $abr) }
        'aac'  { return @('-vn', '-c:a', 'aac', '-b:a', $abr) }
        'opus' { $o = switch ($Quality) { 'low' { '64k' } 'high' { '192k' } default { '128k' } }; return @('-vn', '-c:a', 'libopus', '-b:a', $o) }
        'flac' { return @('-vn', '-c:a', 'flac') }
        'wav'  { return @('-vn', '-c:a', 'pcm_s16le') }
        'webm' { $crf = switch ($Quality) { 'low' { '40' } 'high' { '24' } default { '32' } }
                 return @('-c:v', 'libvpx-vp9', '-crf', $crf, '-b:v', '0', '-c:a', 'libopus', '-b:a', '128k') }
        'avi'  { $crf = switch ($Quality) { 'low' { '28' } 'high' { '18' } default { '23' } }
                 return @('-c:v', 'libx264', '-crf', $crf, '-c:a', 'libmp3lame', '-b:a', $abr) }
        default { $crf = switch ($Quality) { 'low' { '28' } 'high' { '18' } default { '23' } }
                  return @('-c:v', 'libx264', '-crf', $crf, '-preset', 'medium', '-c:a', 'aac', '-b:a', $abr) }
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
            Write-Red "  [X] Conversion to $Format failed - file kept in $StagingDir"
            return $null
        }
    }
    Remove-Item -LiteralPath $StagingDir -Recurse -Force -ErrorAction SilentlyContinue
    return $target
}
