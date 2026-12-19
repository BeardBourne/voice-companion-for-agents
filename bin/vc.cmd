@echo off
rem Voice Companion command line of the plugin for Windows. Safe to copy onto your PATH.
setlocal
set "VC_LAUNCHER=%~dp0vc.cmd"
call "%~dp0vc-python.cmd" "%~dp0..\vc_agents\cli.py" %*
exit /b %ERRORLEVEL%
