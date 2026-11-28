@echo off
setlocal
pushd "%~dp0"

set "PYTHON=python"
if exist "%~dp0..\.venv\Scripts\python.exe" set "PYTHON=%~dp0..\.venv\Scripts\python.exe"

"%PYTHON%" build_search_chaos.py
set "BUILD_EXIT_CODE=%ERRORLEVEL%"

if not "%BUILD_EXIT_CODE%"=="0" (
    echo.
    echo Build failed with exit code %BUILD_EXIT_CODE%.
    pause
)

popd
exit /b %BUILD_EXIT_CODE%
