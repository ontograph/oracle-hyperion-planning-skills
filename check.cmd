@echo off
rem Shortcut: the checker lives in the hyperion-connections skill.  check.cmd [--install] [install.py arguments]
call "%~dp0hyperion-connections\scripts\check.cmd" %*
exit /b %ERRORLEVEL%
