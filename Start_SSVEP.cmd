@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
if not defined SSVEP_PYTHON (
    set "SSVEP_PYTHON=%~dp0.ssvep-env\python.exe"
    set "PATH=%~dp0.ssvep-env\Library\bin;%~dp0.ssvep-env\Scripts;%PATH%"
)
if not exist "%SSVEP_PYTHON%" (
    echo Run Setup_SSVEP.ps1 first to install the project environment.
    pause
    exit /b 1
)
"%SSVEP_PYTHON%" -B -u start_ssvep.py %*
set "SSVEP_EXIT_CODE=%ERRORLEVEL%"
if not "%SSVEP_EXIT_CODE%"=="0" pause
exit /b %SSVEP_EXIT_CODE%
