# Dota Shop Advisor setup: Python, packages, Windows OCR and Dota's official Game State Integration file.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Find-Python {
    foreach ($path in "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe", "$env:ProgramFiles\Python312\python.exe") {
        if (Test-Path $path) { return $path }
    }
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $found = cmd /c "py -3.12 -c ""import sys; print(sys.executable)"" 2>nul"
        if ($found) { return $found }
    }
}

Write-Host "1/5 Python 3.12"
$python = Find-Python
if (-not $python) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "Python 3.12 is missing. Install version 3.12 from https://www.python.org/downloads/ and run INSTALL.bat again."
    }
    winget install --id Python.Python.3.12 --exact --scope user --accept-package-agreements --accept-source-agreements
    $failed = $LASTEXITCODE
    $python = Find-Python
    if ($failed -and -not $python) { throw "Python 3.12 could not be installed. Check the internet connection, or install 3.12 from https://www.python.org/downloads/ and run INSTALL.bat again." }
    if (-not $python) { throw "Python was installed but cannot be found. Restart the PC and run INSTALL.bat again." }
}

Write-Host "2/5 Packages"
if (-not (Test-Path .venv\Scripts\python.exe)) { & $python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt
if ($LASTEXITCODE) { throw "Packages could not be installed. Check the internet connection and try again." }

Write-Host "3/5 Windows text recognition (OCR)"
$test = "import sys; from winrt.windows.media.ocr import OcrEngine; from winrt.windows.globalization import Language; sys.exit(0 if OcrEngine.is_language_supported(Language('en')) else 3)"
.\.venv\Scripts\python.exe -c $test
if ($LASTEXITCODE -eq 3) {
    Write-Host "    The English OCR pack is missing and will be installed. Accept the administrator prompt."
    Start-Process powershell -Verb RunAs -Wait -ArgumentList '-NoProfile -Command "Add-WindowsCapability -Online -Name Language.OCR~~~en-US~0.0.1.0"'
    .\.venv\Scripts\python.exe -c $test
}
if ($LASTEXITCODE) { throw "English OCR is not available. Add 'English (United States)' in Settings > Time & language > Language and try again." }
.\.venv\Scripts\python.exe ocr_check.py
if ($LASTEXITCODE) { throw "The OCR test failed." }

Write-Host "4/5 Dota 2 config"
$steam = (Get-ItemProperty HKCU:\Software\Valve\Steam).SteamPath
$libraries = @($steam)
$list = "$steam\steamapps\libraryfolders.vdf"
if (Test-Path $list) {
    $libraries += Select-String -Path $list -Pattern '"path"\s+"([^"]+)"' | ForEach-Object { $_.Matches[0].Groups[1].Value -replace '\\\\', '\' }
}
$dota = $libraries | ForEach-Object { "$_\steamapps\common\dota 2 beta\game\dota" } | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $dota) { throw "Dota 2 folder not found." }
$cfg = "$dota\cfg\gamestate_integration"
New-Item -ItemType Directory -Force $cfg | Out-Null
Copy-Item gamestate_integration_shopadvisor.cfg $cfg -Force

Write-Host "5/5 Counting users (optional)"
if (Test-Path run\usage.json) {
    Write-Host "    You already answered this."
} elseif (-not $env:CI) {
    Write-Host "    May this PC be counted as a user? Once a day the overlay would send three things: a random ID made on"
    Write-Host "    this PC, the overlay version and the label language. No name, no Steam ID, no match data, no IP address stored."
    Write-Host "    It works the same if you say no. To change it later: .venv\Scripts\python.exe usage.py no"
    $answer = Read-Host "    Count me (y/n)"
    .\.venv\Scripts\python.exe usage.py $(if ($answer -match '^\s*(y|yes)\s*$') { "yes" } else { "no" })
}

Write-Host ""
Write-Host "Setup is done. One thing left:" -ForegroundColor Green
Write-Host "  Steam > Dota 2 > Properties > Launch Options, add:  -gamestateintegration"
Write-Host "  Restart Dota if it is open, then double-click START.bat."
