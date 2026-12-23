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
& $python -c "import comtypes.client; print(comtypes.client.GetModule('UIAutomationCore.dll').__name__)"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $python -m unittest -v test_mvp
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $python -m PyInstaller --noconfirm --clean --windowed --onedir --name 'Turing Dashboard' --icon dashboard.ico --add-data 'settings.defaults.json;.' --add-data 'dashboard.ico;.' --add-data 'vendor;vendor' --add-data 'LICENSE;.' --collect-all winrt --hidden-import winrt.windows.ui.notifications.management --hidden-import winrt.windows.ui.notifications --hidden-import winrt.windows.applicationmodel --hidden-import winrt.windows.foundation.collections --hidden-import win32com.client --hidden-import pythoncom --hidden-import pystray._win32 --hidden-import serial --hidden-import serial.tools.list_ports --hidden-import numpy --paths vendor --hidden-import library.lcd.lcd_comm --hidden-import library.lcd.lcd_comm_rev_a --hidden-import library.lcd.lcd_comm_rev_b --hidden-import library.lcd.lcd_comm_rev_c --hidden-import library.lcd.lcd_comm_rev_d --hidden-import library.lcd.serialize --hidden-import logging.handlers --hidden-import win32timezone --hidden-import pywintypes --hidden-import win32com.client.dynamic --hidden-import win32com.client.gencache --hidden-import win32com.client.util --hidden-import win32com.client.genpy --hidden-import win32com.propsys.propsys --hidden-import win32com.propsys.pscon --hidden-import win32process --collect-submodules comtypes.client --collect-submodules comtypes.gen --hidden-import comtypes.gen.UIAutomationClient tray_app.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$report = Join-Path (Get-Location) 'portable-self-test.json'
$process = Start-Process -FilePath 'dist/Turing Dashboard/Turing Dashboard.exe' -ArgumentList '--self-test', ('"' + $report + '"') -Wait -PassThru
if (!(Test-Path $report)) { throw 'Portable self-test did not produce a report' }
Get-Content $report
if ($process.ExitCode -ne 0) { throw 'Portable executable failed its import/COM self-test' }
Copy-Item README.md 'dist/Turing Dashboard/README.md'
Write-Host "Build complete: dist/Turing Dashboard/Turing Dashboard.exe"
