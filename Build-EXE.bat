@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONDONTWRITEBYTECODE=1"
set "PIP_DISABLE_PIP_VERSION_CHECK=1"
set "LOG=build.log"
echo Kick Drops Miner build > "%LOG%"
echo [1/4] Checking Python 3.12 and creating the local build environment...
if exist ".venv\Scripts\python.exe" goto dependencies
py -3.12 -c "import tkinter" >nul 2>&1
if errorlevel 1 goto fallback
py -3.12 -m venv .venv >> "%LOG%" 2>&1
if errorlevel 1 goto fail
goto dependencies

:fallback
python -c "import sys,tkinter;sys.exit(sys.version_info[:2] != (3,12))" >nul 2>&1
if errorlevel 1 (
    echo Install Python 3.12 for Windows with Tcl/Tk, pip and the Python launcher. >> "%LOG%"
    goto fail
)
python -m venv .venv >> "%LOG%" 2>&1
if errorlevel 1 goto fail

:dependencies
set "PY=.venv\Scripts\python.exe"
"%PY%" -c "import sys,tkinter;sys.exit(sys.version_info[:2] != (3,12))" >> "%LOG%" 2>&1
if errorlevel 1 (
    echo The local .venv is not usable. Extract a fresh copy and run this file again. >> "%LOG%"
    goto fail
)
echo [2/4] Installing build dependencies. The first run needs internet access...
"%PY%" -m pip install --no-input -r requirements.txt >> "%LOG%" 2>&1
if errorlevel 1 goto fail
echo [3/4] Running offline tests...
"%PY%" -m unittest discover -v >> "%LOG%" 2>&1
if errorlevel 1 goto fail
echo [4/4] Building and checking the Windows executable...
"%PY%" -m PyInstaller --noconfirm --distpath "build\checked" KickDropsMiner.spec >> "%LOG%" 2>&1
if errorlevel 1 goto fail
start "" /wait "build\checked\KickDropsMiner.exe" --self-test
if errorlevel 1 (
    echo The executable self-test failed. See kick-test-error.log if available. >> "%LOG%"
    goto fail
)
if not exist "dist" mkdir "dist"
copy /y "build\checked\KickDropsMiner.exe" "dist\KickDropsMiner.exe" >> "%LOG%" 2>&1
if errorlevel 1 goto fail
echo BUILD PASSED >> "%LOG%"
echo Ready: "%CD%\dist\KickDropsMiner.exe"
if /i not "%~1"=="--no-pause" pause
exit /b 0

:fail
echo Build failed. Review build.log in this folder for details.
type "%LOG%"
if /i not "%~1"=="--no-pause" pause
exit /b 1
