@echo off
rem Hyperion skills: check (and install) everything they need - Windows cmd / PowerShell / double-click.
rem Lives in the hyperion-connections skill, so every Hyperion skill finds it at <skill>\..\hyperion-connections\scripts\check.cmd.
rem   check.cmd             check Python 3.9+, its modules, the API clients, third-party wheels; prints a fix for each problem
rem   check.cmd --install   the same, then install the skills into %USERPROFILE%\.claude\skills (install.py in the skills source folder)
rem   other arguments go to install.py, e.g.  check.cmd --install --copy
rem Python: HYPERION_PYTHON if set, else the first 3.9+ of: py -3, python, python3.
rem Last line:  RESULT {json}.  Exit: 0 ok, 2 problem.
setlocal
set "HERE=%~dp0"

set "PYEXE="
set "OLD="
if defined HYPERION_PYTHON call :try "%HYPERION_PYTHON%"
if not defined PYEXE call :try py -3
if not defined PYEXE call :try python
if not defined PYEXE call :try python3
if not defined PYEXE goto nopython

echo OK       Python launcher: %PYEXE%
call :tools
%PYEXE% "%HERE%hyperion_check.py" %*
set "RC=%ERRORLEVEL%"
if not defined CLAUDECODE echo %cmdcmdline% | findstr /i /c:"/c" >nul && pause
exit /b %RC%

:try
%* -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1
if not errorlevel 1 (set "PYEXE=%*" & exit /b 0)
for /f "delims=" %%v in ('call %* -c "import sys; print(sys.version.split()[0])" 2^>nul') do set "OLD=%OLD% %* %%v;"
exit /b 0

:tools
rem Claude Code on Windows runs its shell commands with Git Bash (Git for Windows)
where git >nul 2>&1
if errorlevel 1 (
  echo MISSING  Git for Windows - Claude Code needs it for its shell.
  echo          Fix: winget install -e --id Git.Git   or https://git-scm.com/download/win  then open a new window
) else (
  echo OK       Git for Windows
)
where claude >nul 2>&1
if errorlevel 1 (
  echo OPTIONAL Claude Code not on PATH: install it from https://claude.com/claude-code
) else (
  echo OK       Claude Code
)
exit /b 0

:nopython
echo MISSING  Python 3.9 or newer
if defined OLD echo          found only older versions:%OLD%
echo   How to fix - pick one:
echo     winget install -e --id Python.Python.3.12
echo     or download it from https://www.python.org/downloads/windows/ and tick "Add python.exe to PATH"
where python 2>nul | findstr /i "WindowsApps" >nul
if not errorlevel 1 (
  echo   Note: "python" here is only the Microsoft Store placeholder. Install Python as above, or turn it off:
  echo         Settings ^> Apps ^> Advanced app settings ^> App execution aliases ^> python.exe / python3.exe: Off
)
echo   Then open a NEW cmd window and run check.cmd again.
echo   Already installed somewhere else? set HYPERION_PYTHON=C:\full\path\python.exe
call :tools
echo RESULT {"ok": false, "error": "Python 3.9 or newer was not found; see the fix printed above"}
if not defined CLAUDECODE echo %cmdcmdline% | findstr /i /c:"/c" >nul && pause
exit /b 2
