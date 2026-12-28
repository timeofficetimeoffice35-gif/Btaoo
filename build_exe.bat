@echo off
REM ============================================================
REM  Builds a single, self-contained Btaoo.exe from lan_messenger.py
REM  No remote loader, no internet fetch at runtime - everything
REM  the app needs is baked into this one file.
REM
REM  Run this ON WINDOWS, in the folder that contains
REM  lan_messenger.py (and this .bat file).
REM ============================================================

where python >nul 2>nul
if errorlevel 1 (
    echo Python was not found on PATH. Install Python 3.x from python.org first.
    pause
    exit /b 1
)

echo Installing build requirements (pyinstaller, pillow)...
python -m pip install --upgrade pyinstaller pillow

echo.
echo Building Btaoo.ico from the app's own icon generator...
python lan_messenger.py --make-icon

echo.
echo Building the standalone exe (this can take a minute or two)...
python -m PyInstaller --noconfirm --onefile --windowed --name Btaoo ^
    --icon btaoo.ico ^
    lan_messenger.py

echo.
if exist dist\Btaoo.exe (
    echo Done. Your exe is at:  dist\Btaoo.exe
    echo You can copy dist\Btaoo.exe anywhere permanent ^(e.g. Program Files\Btaoo\^)
    echo and run setup_autostart.bat next to it to make it start after login.
) else (
    echo Build did not produce dist\Btaoo.exe - scroll up for the error.
)
pause
