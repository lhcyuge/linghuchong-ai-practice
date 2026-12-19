@echo off
setlocal
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONUTF8=1"
set "PY="
set "PYMODE="
if defined F04_BOOTSTRAP_PYTHON call :probe "%F04_BOOTSTRAP_PYTHON%"
for /f "delims=" %%I in ('where py 2^>nul') do if not defined PY call :probe "%%I" -3.13
if not defined PY for /f "delims=" %%I in ('where python 2^>nul') do if not defined PY call :probe "%%I"
if not defined PY goto missing
"%PY%" %PYMODE% -I -B -X utf8 "%~dp0student_entry.py" %*
exit /b %errorlevel%
:probe
set "PARENT=%~dp1"
if /i not "%PARENT:\WindowsApps\=%"=="%PARENT%" exit /b 0
"%~1" %~2 -I -B -c "import platform,struct,sys;sys.exit(0 if sys.implementation.name=='cpython' and sys.version_info[:2]==(3,13) and struct.calcsize('P')==8 and platform.machine().lower() in ('amd64','x86_64') else 1)" >nul 2>nul
if errorlevel 1 exit /b 0
set "PY=%~1"
set "PYMODE=%~2"
exit /b 0
:missing
echo CPython 3.13 x64 not found. No installation attempted. Set F04_BOOTSTRAP_PYTHON to your prepared interpreter.
exit /b 2
