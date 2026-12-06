#!/bin/sh
# Hyperion skills: check (and install) everything they need - macOS, Linux, Windows Git Bash.
# Lives in the hyperion-connections skill, so every Hyperion skill finds it at <skill>/../hyperion-connections/scripts/check.sh.
#   sh check.sh              check Python 3.9+, its modules, the API clients, third-party wheels; prints a fix for each problem
#   sh check.sh --install    the same, then install the skills into ~/.claude/skills (install.py in the skills source folder)
#   other arguments go to install.py, e.g.  sh check.sh --install --copy
# Python: HYPERION_PYTHON if set, else the first 3.9+ of: ~/.local/bin/python3.13 ... python3.9, python3.13 ... python3.9, python3, python, py -3.
# Last line:  RESULT {json}.  Exit: 0 ok, 2 problem.
here=$(cd "$(dirname "$0")" && pwd -P)         # -P: the real folder, also when reached through a skills symlink

ok() { "$@" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; }
ver() { "$@" -c 'import sys; print(sys.version.split()[0])' 2>/dev/null; }

found=
old=
try() {
  [ -n "$found" ] && return
  if ok "$@"; then
    found="$*"
  else
    v=$(ver "$@")
    [ -n "$v" ] && old="$old $* ($v);"
  fi
}
[ -n "$HYPERION_PYTHON" ] && try "$HYPERION_PYTHON"
for p in "$HOME/.local/bin/python3.13" "$HOME/.local/bin/python3.12" "$HOME/.local/bin/python3.11" \
         "$HOME/.local/bin/python3.10" "$HOME/.local/bin/python3.9" python3.13 python3.12 python3.11 python3.10 python3.9 python3 python; do
  command -v "$p" >/dev/null 2>&1 && try "$p"
done
command -v py >/dev/null 2>&1 && try py -3

os=$(uname -s 2>/dev/null)
if [ -z "$found" ]; then
  echo "MISSING  Python 3.9 or newer"
  [ -n "$old" ] && echo "         found only older versions:$old"
  echo "  How to fix:"
  case "$os" in
    Darwin)
      echo "    brew install python@3.12          (Homebrew: https://brew.sh)"
      echo "    or the macOS installer from https://www.python.org/downloads/macos/ (includes Tk for the 'gui' window)"
      echo "    then open a new terminal and run:  sh check.sh" ;;
    MINGW*|MSYS*|CYGWIN*)
      echo "    winget install -e --id Python.Python.3.12"
      echo "    or https://www.python.org/downloads/windows/ - tick 'Add python.exe to PATH'"
      echo "    if 'python' opens the Microsoft Store: Settings > Apps > Advanced app settings > App execution aliases,"
      echo "    turn off python.exe and python3.exe"
      echo "    then open a NEW Git Bash window and run:  sh check.sh" ;;
    *)
      ID=; vid=
      [ -r /etc/os-release ] && . /etc/os-release && vid=${VERSION_ID%%.*}
      case "$ID" in
        rhel|centos|ol|rocky|almalinux)
          if [ "$vid" = "7" ]; then
            echo "    EL7's python3 is 3.6 (too old). Options:"
            echo "      sudo yum install centos-release-scl && sudo yum install rh-python38 rh-python38-python-tkinter"
            echo "      then: HYPERION_PYTHON=/opt/rh/rh-python38/root/usr/bin/python3 sh check.sh"
            echo "      (scl libraries: run 'scl enable rh-python38 bash' first if that python fails to start)"
            echo "    or build Python 3.12 from source into ~/.local (needs gcc, openssl11-devel, zlib-devel, expat-devel, tk-devel)"
          else
            echo "    sudo dnf install python3.11 python3.11-tkinter"
          fi ;;
        fedora)        echo "    sudo dnf install python3 python3-tkinter" ;;
        ubuntu|debian) echo "    sudo apt-get install python3 python3-tk" ;;
        *)             echo "    install python3 (3.9 or newer) with your package manager, or from https://www.python.org/downloads/" ;;
      esac
      echo "    then run:  sh check.sh   (or set HYPERION_PYTHON to the full path of python3)" ;;
  esac
  echo 'RESULT {"ok": false, "error": "Python 3.9 or newer was not found; see the fix printed above"}'
  exit 2
fi
echo "OK       Python launcher: $found"

# Claude Code itself (informational): on Windows it needs Git for Windows, which this Git Bash already is
if command -v claude >/dev/null 2>&1; then
  echo "OK       Claude Code: $(command -v claude)"
else
  echo "OPTIONAL Claude Code not on PATH: install it from https://claude.com/claude-code (the skills are used from Claude Code)"
fi

if [ "$found" = "py -3" ]; then
  exec py -3 "$here/hyperion_check.py" "$@"
fi
exec "$found" "$here/hyperion_check.py" "$@"    # one word, even with spaces (C:/Program Files/...)
