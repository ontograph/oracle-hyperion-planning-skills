#!/bin/sh
# Shortcut: the checker lives in the hyperion-connections skill.  sh check.sh [--install] [install.py arguments]
here=$(cd "$(dirname "$0")" && pwd -P)
exec sh "$here/hyperion-connections/scripts/check.sh" "$@"
