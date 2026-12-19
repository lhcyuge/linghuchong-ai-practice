@echo off
setlocal
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONUTF8=1"
set "PYMODE="
set "PY=%F04_PYTHON%"
if not defined PY set "PY=%~dp0..\_local_env\Scripts\python.exe"
if exist "%PY%" goto invoke
if /I "%~1"=="demo" goto offline
if /I "%~1"=="replay" goto offline
goto unavailable
:offline
set "PY="
set "PYMODE="
if defined F04_BOOTSTRAP_PYTHON call :probe "%F04_BOOTSTRAP_PYTHON%"
for /f "delims=" %%I in ('where py 2^>nul') do if not defined PY call :probe "%%I" -3.13
if not defined PY for /f "delims=" %%I in ('where python 2^>nul') do if not defined PY call :probe "%%I"
if defined PY goto invoke
goto unavailable
if not exist "%PY%" goto unavailable
:invoke
if /I "%~1"=="minimal" goto minimal
"%PY%" %PYMODE% -B -X utf8 "%~dp0agent.py" %*
exit /b %ERRORLEVEL%
:minimal
"%PY%" %PYMODE% -B -X utf8 "%~dp0minimal_example.py" %2 %3 %4 %5 %6 %7
exit /b %ERRORLEVEL%
:unavailable
echo {"mode":"UNAVAILABLE","reason":"Use approved MCP 2.3.0 isolated environment or set F04_PYTHON."}
exit /b 2
:probe
set "PARENT=%~dp1"
if /i not "%PARENT:\WindowsApps\=%"=="%PARENT%" exit /b 0
"%~1" %~2 -I -B -c "import sys;sys.exit(0 if sys.version_info[:2]==(3,13) else 1)" >nul 2>nul
if errorlevel 1 exit /b 0
set "PY=%~1"
set "PYMODE=%~2"
exit /b 0
