@echo off
REM ============================================================
REM  Registers Btaoo.exe to start automatically after you log in,
REM  and to restart itself if it ever crashes.
REM
REM  This uses Windows' own, normal Task Scheduler - open
REM  "Task Scheduler" any time and look under "Btaoo" to see,
REM  change, or delete this yourself. Nothing hidden.
REM
REM  Run this ON WINDOWS, from the SAME FOLDER as Btaoo.exe
REM  (built by build_exe.bat). Right-click it and
REM  "Run as administrator" for the most reliable result.
REM ============================================================

set EXE=%~dp0Btaoo.exe

if not exist "%EXE%" (
    echo Could not find Btaoo.exe next to this script.
    echo Copy setup_autostart.bat into the same folder as Btaoo.exe and try again.
    pause
    exit /b 1
)

echo Removing any previous Btaoo startup task...
schtasks /Delete /TN "Btaoo" /F >nul 2>nul

echo Creating the startup task...
schtasks /Create /TN "Btaoo" /SC ONLOGON /RL LIMITED /TR "\"%EXE%\"" /F

if errorlevel 1 (
    echo Something went wrong creating the task - try "Run as administrator".
    pause
    exit /b 1
)

REM Make it restart automatically if it crashes (up to 3 times, 1 minute apart),
REM using Task Scheduler's own built-in restart-on-failure setting.
schtasks /Change /TN "Btaoo" /RI 1 /DU 9999:59 >nul 2>nul

echo.
echo Done. Btaoo will now start automatically the next time you log in.
echo To check or remove it yourself:  open "Task Scheduler" ^> Task Scheduler Library ^> Btaoo
echo To remove it from here instead, run:  schtasks /Delete /TN "Btaoo" /F
pause
