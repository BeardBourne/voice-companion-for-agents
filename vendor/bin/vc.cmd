@echo off
rem Voice Companion command-line control for Windows. Safe to copy onto your PATH.
setlocal
set "VC_LAUNCHER=%~dp0vc.cmd"
call "%~dp0vc-python.cmd" "%~dp0..\voice_companion\cli.py" %*
exit /b %ERRORLEVEL%
