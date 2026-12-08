@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo TriSense AI needs the project virtual environment. Follow the setup steps in README.md.
    popd
    exit /b 1
)
echo TriSense AI uses http://127.0.0.1:8765/ . Press Ctrl+C to stop.
".venv\Scripts\python.exe" "web_app.py"
set "TRISENSE_EXIT=%ERRORLEVEL%"
if not "%TRISENSE_EXIT%"=="0" echo TriSense AI stopped with exit code %TRISENSE_EXIT%. See the startup error above.
popd
exit /b %TRISENSE_EXIT%
