@echo off
rem Run a Python entry point of the plugin with the engine's chosen interpreter.
rem The choice is the engine's, made in one place: vendor\bin\vc-python.cmd.
setlocal
call "%~dp0..\vendor\bin\vc-python.cmd" %*
exit /b %ERRORLEVEL%
