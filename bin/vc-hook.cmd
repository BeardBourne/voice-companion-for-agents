@echo off
rem Entry point for Voice Companion hooks on Windows: vc-hook.cmd <name> runs the matching hook module.
rem A session keeps the hooks it loaded when it started, so after an update it may name a hook that is gone.
rem That is silence, not an error: an error shows in the session, and a failed prompt hook can hold the prompt.
setlocal
set "ROOT=%~dp0.."
if not exist "%ROOT%\vc_agents\claude_code\%~1_hook.py" (
    more >nul 2>nul
    exit /b 0
)
rem The interpreter is the engine's own: the private environment made by `vc setup`, or the Python that
rem install.ps1 put in %VC_HOME%\python. Without either, the hook does nothing, and a session's start
rem says so once (no_python.cmd).
if defined VC_HOME (set "VC_DIR=%VC_HOME%") else (set "VC_DIR=%USERPROFILE%\.voice-companion")
if exist "%VC_DIR%\venv\Scripts\python.exe" goto vc_run
if exist "%VC_DIR%\python\python.exe" goto vc_run
call "%ROOT%\vc_agents\claude_code\no_python.cmd" "%~1"
exit /b 0
:vc_run
call "%ROOT%\bin\vc-python.cmd" "%ROOT%\vc_agents\claude_code\%~1_hook.py"
exit /b %ERRORLEVEL%
