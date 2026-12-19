@echo off
setlocal DisableDelayedExpansion
setlocal
set "F03_API_KEY="
chcp 65001 >nul
if not exist "%~dp0student_entry.py" goto incomplete
set "PY="
set "PYMODE="
if exist "%~dp0python\python.exe" call :probe "%~dp0python\python.exe"
if not defined PY for /f "delims=" %%I in ('where.exe python.exe 2^>nul') do if not defined PY call :probe "%%I"
if not defined PY for /f "delims=" %%I in ('where.exe py.exe 2^>nul') do if not defined PY call :probe "%%I" -3
if not defined PY goto missing
endlocal & set "PY=%PY%" & set "PYMODE=%PYMODE%"
if not defined F03_API_KEY goto launch
for %%A in (%*) do (
    if /i "%%~A"=="help" goto isolated
    if /i "%%~A"=="-h" goto isolated
    if /i "%%~A"=="--help" goto isolated
)
if /i "%~1"=="offline" goto isolated
for %%A in (offline human demo) do if /i "%~2"=="%%A" goto isolated
if "%~1"=="2" if "%~2"=="minimal" goto isolated
if /i "%~1"=="status" goto info
if /i "%~1"=="reset-key" goto info
if /i "%~1"=="check" if not "%~2"=="--live" goto info
if /i "%~2"=="check" if not "%~3"=="--live" goto info
for %%A in (1 2 3 4) do if "%~1"=="%%A" if "%~2"=="" goto isolated
goto launch
:info
set "F03_API_KEY="
1>&2 echo F03_API_KEY 环境变量已接管，本地命令不读取密钥。
"%PY%" %PYMODE% -I -X utf8 -B -c "import sys;sys.path.insert(0,sys.argv[1]);import student_entry;sys.exit(student_entry.local_env_info(sys.argv[2:]))" "%~dp0." %*
set "RC=%errorlevel%"
goto done
:isolated
set "F03_API_KEY="
1>&2 echo F03_API_KEY 环境变量已接管联网练习，此命令不使用密钥。
:launch
"%PY%" %PYMODE% -I -X utf8 -B "%~dp0student_entry.py" %*
set "RC=%errorlevel%"
goto done
:probe
set "PARENT=%~dp1"
if /i not "%PARENT:\WindowsApps\=%"=="%PARENT%" exit /b 0
"%~1" %~2 -I -B -c "import sys,ssl,sqlite3,ctypes,getpass,http.client,json; sys.exit(0 if sys.version_info[:2] >= (3,11) else 1)" >nul 2>nul
if not "%errorlevel%"=="0" exit /b 0
set "PY=%~1"
set "PYMODE=%~2"
exit /b 0
:incomplete
echo 缺少课程入口文件，请检查课包是否完整。
set "RC=2"
goto done
:missing
echo 未找到可用的 Python 3.11 或更高版本，请检查课包和系统环境。
set "RC=1"
:done
if "%~1"=="" if not "%RC%"=="0" pause
exit /b %RC%
