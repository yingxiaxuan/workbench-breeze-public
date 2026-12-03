@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"

rem The release ships its own private Python runtime; use it when present.
if exist "%~dp0runtime\python\pythonw.exe" (
  start "" "%~dp0runtime\python\pythonw.exe" "%~dp0app.pyw"
  exit /b 0
)

rem Development checkout: prefer an explicit override, then the py launcher,
rem then PATH.
if defined BREEZE_TTS_PYTHONW (
  set "PYW=%BREEZE_TTS_PYTHONW%"
  goto :launch
)

for %%P in (py.exe) do if not defined PYW if not "%%~$PATH:P"=="" (
  set "PYW="
  for /f "delims=" %%V in ('py -3.14 -c "import sys; print(sys.executable)" 2^>nul') do (
    set "PYW=%%~dpVpythonw.exe"
  )
)

if not defined PYW for %%P in (pythonw.exe) do if not "%%~$PATH:P"=="" set "PYW=%%~$PATH:P"

if not defined PYW (
  echo [配音导演台] 未找到内置 Python 运行环境，也没有可用的系统 Python 3.14。
  echo   发行版：请先把“本体运行环境”压缩包解压到本目录，或重新运行安装程序。
  echo   开发版：设置 BREEZE_TTS_PYTHONW 为 pythonw.exe 的完整路径，或安装带 pywebview 的 Python 3.14。
  pause
  exit /b 1
)

:launch
if not exist "%PYW%" (
  echo [配音导演台] pythonw.exe 不存在：
  echo   %PYW%
  pause
  exit /b 1
)

start "" "%PYW%" "%~dp0app.pyw"
