# build-linux.ps1 - builds the Linux executable from Windows using WSL
# One-time setup (PowerShell as admin):  wsl --install -d Ubuntu-22.04   then reboot and create a user.
$ErrorActionPreference = 'Continue'

if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
    Write-Host "ERROR: WSL is not installed. Run 'wsl --install -d Ubuntu-22.04' as administrator and reboot." -ForegroundColor Red
    exit 1
}

# Build inside the Linux filesystem: much faster than /mnt/c and avoids Windows permission/line-ending issues
$src = (wsl.exe wslpath -a ($PSScriptRoot -replace '\\', '/')).Trim()
$bash = @"
set -e
if ! dpkg -s python3-tk python3-venv binutils >/dev/null 2>&1; then
  echo 'Installing build dependencies (you may be asked for your WSL password)...'
  sudo apt-get update -qq && sudo apt-get install -y -qq python3 python3-venv python3-tk binutils
fi
rm -rf ~/tak-build && mkdir -p ~/tak-build
cp '$src'/*.py '$src'/*.spec '$src'/*.sh ~/tak-build/
cd ~/tak-build
sed -i 's/\r$//' *.sh
bash build.sh
rm -rf '$src/dist-linux' && mkdir -p '$src/dist-linux'
cp -r dist/. '$src/dist-linux/'
"@ -replace "`r", ""

wsl.exe -e bash -c $bash
if ($LASTEXITCODE -eq 0) {
    Write-Host "`nLinux build copied to: $PSScriptRoot\dist-linux" -ForegroundColor Green
    Write-Host "Note: the executable bit is lost on NTFS - on Linux run: chmod +x Tak-Playlist-Downloader *.sh" -ForegroundColor Yellow
} else {
    Write-Host "`nLinux build failed (exit code $LASTEXITCODE)" -ForegroundColor Red
    exit 1
}
