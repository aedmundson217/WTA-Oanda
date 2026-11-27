@echo off
REM Start the 12 OANDA practice bots (hidden, no windows). See OANDA-Bots.ps1.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0OANDA-Bots.ps1" start %*
pause
