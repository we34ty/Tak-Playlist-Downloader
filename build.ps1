# build.ps1 - builds Tak-Playlist-Downloader.exe with PyInstaller (Windows)
$ErrorActionPreference = 'Continue'
Set-Location -LiteralPath $PSScriptRoot

Write-Host "========================================" -ForegroundColor Cyan
Write-Host "Tak Playlist Downloader - Build Script" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan

$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) { $python = Get-Command py -ErrorAction SilentlyContinue }
if (-not $python) {
    Write-Host "ERROR: Python not found. Install it from https://python.org" -ForegroundColor Red
    Read-Host "Press Enter to exit"; exit 1
}
Write-Host "Python found: $(& $python.Source --version 2>&1)" -ForegroundColor Green

Write-Host "`nInstalling build requirements..." -ForegroundColor Yellow
& $python.Source -m pip install --upgrade pyinstaller pystray pillow
if ($LASTEXITCODE -ne 0) {
    Write-Host "Failed to install packages. Try: python -m pip install pyinstaller pystray pillow" -ForegroundColor Red
    Read-Host "Press Enter to exit"; exit 1
}

Write-Host "`nCleaning previous build..." -ForegroundColor Yellow
foreach ($d in @('build', 'dist')) { if (Test-Path $d) { Remove-Item -Recurse -Force $d } }

Write-Host "`nBuilding executable (this may take a few minutes)..." -ForegroundColor Yellow
& $python.Source -m PyInstaller --noconfirm --clean "Tak-Playlist-Downloader.spec"
if ($LASTEXITCODE -ne 0) {
    Write-Host "BUILD FAILED!" -ForegroundColor Red
    Read-Host "Press Enter to exit"; exit 1
}

Write-Host "`nCopying required scripts..." -ForegroundColor Yellow
foreach ($script in @("Download-Playlist.ps1", "Retry-Failed.ps1", "Check-Archive.ps1", "Tak-Common.ps1")) {
    if (Test-Path $script) {
        Copy-Item $script "dist\" -Force
        Write-Host "  [OK] $script" -ForegroundColor Green
    } else {
        Write-Host "  [MISSING] $script" -ForegroundColor Red
    }
}

$exe = "dist\Tak-Playlist-Downloader.exe"
if (Test-Path $exe) {
    $size = [math]::Round((Get-Item $exe).Length / 1MB, 2)
    Write-Host "`nBUILD COMPLETE: $exe ($size MB)" -ForegroundColor Green
    Write-Host "Ship everything in the 'dist' folder together." -ForegroundColor White
}
Read-Host "Press Enter to exit"
