@echo off
setlocal
set "PYTHONDONTWRITEBYTECODE=1"
set "PY="
set "PYMODE="
for /f "delims=" %%I in ('where py 2^>nul') do if not defined PY call :probe "%%I" -3
if not defined PY for /f "delims=" %%I in ('where python 2^>nul') do if not defined PY call :probe "%%I"
if not defined PY goto missing
call "%PY%" %PYMODE% -X utf8 -B "%~dp0student_config.py" %*
exit /b %errorlevel%
:probe
set "PARENT=%~dp1"
if /i not "%PARENT:\WindowsApps\=%"=="%PARENT%" exit /b 0
call "%~1" %~2 -I -B -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3,10) else 1)" >nul 2>nul
if errorlevel 1 exit /b 0
set "PY=%~1"
set "PYMODE=%~2"
exit /b 0
:missing
echo Python 3.10+ not found. This lesson will not install anything.
exit /b 1
