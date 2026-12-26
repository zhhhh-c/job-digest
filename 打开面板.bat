@echo off
cd /d "%~dp0"
where pythonw >nul 2>nul && (start "" pythonw "%~dp0tools\apply_popup.py" --show & exit /b)
where pyw >nul 2>nul && (start "" pyw "%~dp0tools\apply_popup.py" --show & exit /b)
echo Python not found. Install it from https://www.python.org and tick "Add python.exe to PATH".
pause
