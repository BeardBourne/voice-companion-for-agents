@echo off
rem Run by bin\vc-hook.cmd in a hook's place when the engine's own Python is not installed (see no_python.sh).
rem A hook's output is never seen, so the session shows one line instead, once on this PC, and every later
rem event is silent. Only a session's start and a prompt's hooks say it, whose lines the session shows.
setlocal
more >nul 2>nul
if /i "%~1"=="start" goto vc_say
if /i "%~1"=="confirm" goto vc_say
exit /b 0
:vc_say
if defined VC_HOME (set "VC_DIR=%VC_HOME%") else (set "VC_DIR=%USERPROFILE%\.voice-companion")
if not exist "%VC_DIR%" mkdir "%VC_DIR%" >nul 2>nul
if exist "%VC_DIR%\no-python-said" exit /b 0
> "%VC_DIR%\no-python-said" echo 1
echo {"systemMessage": "Voice Companion needs its own Python. Run install.ps1 once in the Voice Companion engine's folder, then start a new session."}
exit /b 0
