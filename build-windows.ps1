# Build a portable Windows GUI distribution; run after activating a Python venv.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$python = (Get-Command python -ErrorAction Stop).Source
Write-Host "Required build packages:"
Get-Content requirements.txt
Write-Host "PyInstaller"
$answer = Read-Host "Install/check these build dependencies and build the executable? [y/N]"
if ($answer -notmatch '^[Yy]$') { exit 0 }
& $python -m pip install -r requirements.txt pyinstaller
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $python -m unittest -v test_mvp
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $python -m PyInstaller --noconfirm --clean --windowed --onedir --name 'Turing Dashboard' --icon dashboard.ico --add-data 'settings.defaults.json;.' --add-data 'dashboard.ico;.' --add-data 'vendor;vendor' --add-data 'LICENSE;.' --collect-all winrt --hidden-import winrt.windows.ui.notifications.management --hidden-import winrt.windows.ui.notifications --hidden-import winrt.windows.applicationmodel --hidden-import winrt.windows.foundation.collections --hidden-import win32com.client --hidden-import pythoncom --hidden-import pystray._win32 --hidden-import serial --hidden-import serial.tools.list_ports --hidden-import numpy tray_app.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Copy-Item README.md 'dist/Turing Dashboard/README.md'
Write-Host "Build complete: dist/Turing Dashboard/Turing Dashboard.exe"
