@echo off
rem Run a Voice Companion Python entry point with the best available interpreter:
rem the private environment made by `vc setup`, the Python bundled by install.ps1,
rem then a Python on PATH that is not the Store's alias.
setlocal
if defined VC_HOME (set "VC_DIR=%VC_HOME%") else (set "VC_DIR=%USERPROFILE%\.voice-companion")
if exist "%VC_DIR%\venv\Scripts\python.exe" goto vc_venv
if exist "%VC_DIR%\python\python.exe" goto vc_bundled
set "PY="
set "PYARGS="
for /f "delims=" %%P in ('where python 2^>nul') do if not defined PY call :vc_take "%%P"
if defined PY goto vc_run
for /f "delims=" %%P in ('where py 2^>nul') do if not defined PY call :vc_take_py "%%P"
if defined PY goto vc_run
>&2 echo voice-companion: Python was not found. Run install.ps1 to install Voice Companion with its own Python.
exit /b 127
:vc_venv
"%VC_DIR%\venv\Scripts\python.exe" %*
exit /b %ERRORLEVEL%
:vc_bundled
"%VC_DIR%\python\python.exe" %*
exit /b %ERRORLEVEL%
:vc_run
"%PY%" %PYARGS% %*
exit /b %ERRORLEVEL%
:vc_take
if defined PY exit /b 0
set "VC_CAND=%~1"
if /i not "%VC_CAND%"=="%VC_CAND:\WindowsApps\=%" exit /b 0
set "PY=%VC_CAND%"
exit /b 0
:vc_take_py
if defined PY exit /b 0
set "VC_CAND=%~1"
if /i not "%VC_CAND%"=="%VC_CAND:\WindowsApps\=%" exit /b 0
"%~1" -3 -c "import sys" >nul 2>nul
if errorlevel 1 exit /b 0
set "PY=%~1"
set "PYARGS=-3"
exit /b 0
