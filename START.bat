@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\pythonw.exe goto setup
.venv\Scripts\python.exe -c "import mss, winocr, PIL" 2>nul || goto setup
.venv\Scripts\python.exe update.py
start "" .venv\Scripts\pythonw.exe overlay.py --no-record
exit /b 0
:setup
echo Setup is not complete. Run INSTALL.bat first.
pause
exit /b 1
