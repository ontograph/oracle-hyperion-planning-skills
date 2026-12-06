#!/usr/bin/env python3
"""Install the Hyperion skills for Claude Code on this computer: Windows, macOS or Linux. Standard library only.
Usually started by check.cmd / check.sh --install, which first find a usable Python and print fixes for missing pieces.

  install.py --check                # the checks only (hyperion-connections/scripts/hyperion_check.py); write nothing
  install.py                        # check, then install (see below)
  install.py [--target DIR] [--copy] [--api DIR]
  install.py --daily-check [--settings PATH]     # also add a Claude Code SessionStart hook: knowledge.py daily (opt-in)
  install.py --no-daily-check [--settings PATH]  # remove that hook again (only the entry this installer added)
  install.py --download-wheels      # on a computer WITH internet: fetch the wheels in requirements.txt into wheels/
                                    # (add --platform win_amd64 --python-version 3.12 to fetch for another computer)
What the install does:
  1. Links (symlink) every hyperion-* skill folder next to this file into ~/.claude/skills (or --target). Where symlinks are
     not allowed (Windows without Developer Mode) or with --copy, it copies them instead. Run it again after an update.
     It replaces only links and copies it made itself (marker file .hyperion-install); anything else is left alone.
  2. Writes install.json {"api_python": ..., "skills_source": ...} into the connection store folder, so copied skills find
     the API clients and this folder (wheels, install.py).
  3. Third-party packages: requirements.txt lists them, wheels/ holds their .whl files (no internet needed). They are installed
     into <store folder>/site-packages/pyXY, which hyperion_conn.py puts on sys.path for every skill. None are needed today.
Every problem is printed with a fix for this operating system. Last line:  RESULT {json}.  Exit: 0 ok, 2 problem.
"""
import argparse
import json
import ntpath
import os
import shutil
import shlex
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.realpath(__file__))
MARKER = ".hyperion-install"
HOOK_MATCHER = "startup"                                       # ADR-004: the daily check runs on a new session only
sys.path.insert(0, os.path.join(HERE, "hyperion-connections", "scripts"))
import hyperion_check as C                                     # noqa: E402  checks, fixes, wheels (shared with check.sh/cmd)

C.set_source(HERE)


def result(code, **kw):
    kw["ok"] = code == 0
    print("RESULT " + json.dumps(kw, ensure_ascii=False))
    sys.exit(code)


def download_wheels(extra):
    if not C.has_pip():
        result(2, error="pip is missing", fix=C.fix("pip"))
    if not C.requirements():
        result(0, wheels=C.WHEELS, note="requirements.txt lists no packages; nothing to download")
    os.makedirs(C.WHEELS, exist_ok=True)
    cmd = [sys.executable, "-m", "pip", "download", "--only-binary=:all:", "-d", C.WHEELS, "-r", C.REQUIREMENTS] + extra
    print("running: " + " ".join(cmd))
    r = subprocess.run(cmd)
    result(0 if r.returncode == 0 else 2, wheels=C.WHEELS, files=sorted(os.listdir(C.WHEELS)),
           error=None if r.returncode == 0 else "pip download failed (internet or proxy? set HTTPS_PROXY)")


def ours(path):
    """True for a link to a hyperion-* folder or a copy made by this installer: safe to replace."""
    if os.path.islink(path):
        return os.path.basename(os.path.realpath(path)).startswith("hyperion-")
    return os.path.isfile(os.path.join(path, MARKER))


def remove(path):
    if os.path.islink(path) or os.path.isfile(path):
        os.remove(path)
    else:
        shutil.rmtree(path)


def install_skill(src, dst, copy):
    if os.path.lexists(dst):
        if not ours(dst):
            return "skipped: a folder not made by this installer is already there (remove or rename it, then run again)"
        remove(dst)
    if not copy:
        try:
            os.symlink(src, dst, target_is_directory=True)
            return "linked"
        except (OSError, NotImplementedError):
            pass                                               # Windows without Developer Mode/admin: copy instead
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "tests"))
    with open(os.path.join(dst, MARKER), "w", encoding="utf-8") as f:
        f.write(f"copied from {src}; run install.py again after updating the source\n")
    return "copied"


def _hook_parts(knowledge_py, windows, python):
    exe = python or sys.executable
    script = knowledge_py if windows and ntpath.isabs(knowledge_py) else os.path.abspath(knowledge_py)
    return [exe, script, "daily"]


def hook_command(knowledge_py, windows=None, python=None):
    """Shell command of the daily hook: absolute interpreter, absolute knowledge.py, 'daily'.

    Claude Code runs hook commands through bash on every OS (Git Bash on Windows), so every part is quoted with
    shlex.quote, and on Windows the paths use forward slashes (bash would strip the backslashes)."""
    if windows is None:
        windows = os.name == "nt"
    parts = _hook_parts(knowledge_py, windows, python)
    if windows:
        parts = [x.replace("\\", "/") for x in parts]
    return " ".join(shlex.quote(x) for x in parts)


def old_windows_hook_command(knowledge_py, python=None):
    """The command older installers wrote on Windows (subprocess.list2cmdline); only used to find and replace it."""
    return subprocess.list2cmdline(_hook_parts(knowledge_py, True, python))


def is_daily_command(cmd):
    """True for a hook command of the form '<python> <path>/knowledge.py daily' (the text this installer writes)."""
    if not isinstance(cmd, str):
        return False
    m = cmd.rstrip()
    return m.endswith(" daily") and "knowledge.py" in m[:-6][-14:]


def _hook_entries(data):
    """Yield (group, hook) for every SessionStart hook in parsed settings; tolerant of odd shapes."""
    hooks = data.get("hooks") if isinstance(data, dict) else None
    groups = hooks.get("SessionStart") if isinstance(hooks, dict) else None
    for g in groups if isinstance(groups, list) else []:
        for h in (g.get("hooks") if isinstance(g, dict) and isinstance(g.get("hooks"), list) else []):
            yield g, h


def load_settings(path):
    """Parsed settings.json ({} if the file is missing); raises ValueError if it is not a JSON object."""
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        text = f.read()
    data = json.loads(text) if text.strip() else {}
    if not isinstance(data, dict):
        raise ValueError("top level is not a JSON object")
    return data


def save_settings(path, data):
    """Back up an existing file as <path>.hyperion-bak-YYYYMMDDHHMMSS, then write the new content atomically."""
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    backup = None
    if os.path.exists(path):
        backup = path + ".hyperion-bak-" + time.strftime("%Y%m%d%H%M%S")
        shutil.copy2(path, backup)
    fd, tmp = tempfile.mkstemp(prefix=".settings-", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    return backup


def add_daily_hook(path, knowledge_py):
    """Add the SessionStart hook to settings.json at path, keeping everything else. Returns (changed, plain-words message)."""
    try:
        data = load_settings(path)
    except (OSError, ValueError) as e:
        return False, f"{path} is not valid JSON ({e}); I changed nothing. Fix or move the file, then run again."
    cmd = hook_command(knowledge_py)
    old_cmds = {cmd, old_windows_hook_command(knowledge_py)}      # also the old Windows format
    found = [(g, h) for g, h in _hook_entries(data) if isinstance(h, dict) and h.get("command") in old_cmds]
    if any(g.get("matcher") == HOOK_MATCHER and h.get("command") == cmd for g, h in found):
        return False, f"The daily check hook is already in {path}; nothing changed."
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict) or not isinstance(hooks.setdefault("SessionStart", []), list):
        return False, f"{path} has an unexpected 'hooks' layout; I changed nothing."
    upgraded = bool(found)
    if upgraded:                                   # written by an older installer without the matcher: replace it
        hooks["SessionStart"] = _without_daily(hooks["SessionStart"], old_cmds)[0]
    hooks["SessionStart"].append({"matcher": HOOK_MATCHER, "hooks": [{"type": "command", "command": cmd, "timeout": 20}]})
    backup = save_settings(path, data)
    verb = "Updated the daily check hook in" if upgraded else "Added the daily check hook to"
    return True, (f"{verb} {path} (runs at session start: {cmd})."
                  + (f" Backup of the old file: {backup}." if backup else ""))


def _without_daily(groups, cmd=None):
    """(groups without our daily hooks, number removed): `cmd` given (a set) -> exactly those commands, else any '... knowledge.py daily'.
    A group left with no hooks is dropped; other groups and hooks are kept as they are (with or without a matcher)."""
    removed, kept = 0, []
    for g in groups:
        if isinstance(g, dict) and isinstance(g.get("hooks"), list):
            left = [h for h in g["hooks"] if not (isinstance(h, dict) and (
                (isinstance(h.get("command"), str) and h["command"] in cmd) if cmd is not None else is_daily_command(h.get("command"))))]
            removed += len(g["hooks"]) - len(left)
            if not left:
                continue
            g = dict(g, hooks=left)
        kept.append(g)
    return kept, removed


def remove_daily_hook(path):
    """Remove only the hooks whose command is '... knowledge.py daily'. Returns (changed, plain-words message)."""
    if not os.path.exists(path):
        return False, f"{path} does not exist; nothing to remove."
    try:
        data = load_settings(path)
    except (OSError, ValueError) as e:
        return False, f"{path} is not valid JSON ({e}); I changed nothing."
    groups = (data.get("hooks") or {}).get("SessionStart") if isinstance(data.get("hooks"), dict) else None
    if not isinstance(groups, list):
        return False, f"No daily check hook found in {path}; nothing changed."
    kept, removed = _without_daily(groups)
    if not removed:
        return False, f"No daily check hook found in {path}; nothing changed."
    if kept:
        data["hooks"]["SessionStart"] = kept
    else:
        del data["hooks"]["SessionStart"]
        if not data["hooks"]:
            del data["hooks"]
    backup = save_settings(path, data)
    return True, f"Removed {removed} daily check hook entr{'y' if removed == 1 else 'ies'} from {path}. Backup of the old file: {backup}."


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", default=os.path.join(os.path.expanduser("~"), ".claude", "skills"))
    ap.add_argument("--copy", action="store_true", help="copy instead of symlink")
    ap.add_argument("--api", default=os.path.normpath(os.path.join(HERE, os.pardir, "api", "python")))
    ap.add_argument("--check", action="store_true", help="checks only, write nothing")
    ap.add_argument("--download-wheels", action="store_true", help="fetch wheels for requirements.txt (needs internet)")
    ap.add_argument("--daily-check", action="store_true", help="add a Claude Code SessionStart hook running knowledge.py daily")
    ap.add_argument("--no-daily-check", action="store_true", help="remove that hook (only the entry this installer added)")
    ap.add_argument("--settings", default=os.path.join(os.path.expanduser("~"), ".claude", "settings.json"),
                    help="Claude Code settings.json to change for --daily-check / --no-daily-check")
    a, extra = ap.parse_known_args()                         # extra: --platform/--python-version for --download-wheels
    if a.download_wheels:
        download_wheels(extra)
    if extra:
        ap.error("unrecognized arguments: " + " ".join(extra))
    if a.daily_check and a.no_daily_check:
        ap.error("use either --daily-check or --no-daily-check, not both")
    settings = os.path.abspath(os.path.expanduser(a.settings))
    if a.no_daily_check:
        changed, msg = remove_daily_hook(settings)
        print(msg)
        result(0 if "not valid JSON" not in msg else 2, settings=settings, changed=changed)
    api = os.path.abspath(os.path.expanduser(a.api))
    store = C.H.DIR

    rows, problems, warnings = C.checks(api, store)
    for r in rows:
        print(r)
    info = dict(C.info(), api_python=api, warnings=warnings)
    blocking = [p for p in problems if "not installed yet" not in p]   # wheels that are present get installed below
    if blocking or (a.check and problems):
        result(2, error="; ".join(problems), **info)
    if a.check:
        result(0, **info)

    skills = sorted(n for n in os.listdir(HERE) if n.startswith("hyperion-") and os.path.isfile(os.path.join(HERE, n, "SKILL.md")))
    target = os.path.abspath(os.path.expanduser(a.target))
    os.makedirs(target, exist_ok=True)
    done = {}
    for n in skills:
        done[n] = install_skill(os.path.join(HERE, n), os.path.join(target, n), a.copy)
        print(f"{n}: {done[n]}")

    os.makedirs(store, exist_ok=True)
    if os.name == "posix":
        os.chmod(store, 0o700)
    info_file = os.path.join(store, "install.json")
    with open(info_file, "w", encoding="utf-8") as f:
        json.dump({"api_python": api, "skills_source": HERE}, f, indent=2)
    if os.name == "posix":
        os.chmod(info_file, 0o600)                             # same as the store files

    packages = {}
    for name, ver in C.requirements():
        w = C.wheel_for(name, ver)
        packages[name] = C.install_wheel(w, C.vendor_dir(store)) if w else "no wheel: " + C.fix("wheel")
        print(f"package {name}: {packages[name]}")
    bad_pkgs = [n for n, s in packages.items() if not s.startswith("installed")]

    hook = {}
    if a.daily_check:
        kpy = os.path.join(target, "hyperion-knowledge", "scripts", "knowledge.py")
        if "hyperion-knowledge" not in done or done["hyperion-knowledge"].startswith("skipped"):
            msg = "Daily check hook not added: the hyperion-knowledge skill is not installed."
            hook = {"daily_check": False}
        else:
            changed, msg = add_daily_hook(settings, kpy)
            hook = {"daily_check": changed or "already in" in msg}
        print(msg)
        if not hook["daily_check"]:
            done_err = msg
    have_store = os.path.isfile(C.H.STORE)
    gui = os.path.join(target, "hyperion-connections", "scripts", "hyperion_conn.py").replace("\\", "/")
    nxt = [] if have_store else [f'add connections and passwords: {C.PY} "{gui}" gui']
    nxt.append("restart Claude Code, then ask e.g. 'test my hyperion dev connection'")
    skipped = [n for n, s in done.items() if s.startswith("skipped")]
    for s in nxt:
        print("next: " + s)
    errors = ([done_err] if hook and not hook["daily_check"] else []) + ([f"not installed: {', '.join(skipped)}"] if skipped else []) + ([f"packages failed: {', '.join(bad_pkgs)}"] if bad_pkgs else [])
    result(2 if errors else 0, target=target, skills=done, packages=packages, install_info=info_file,
           connections_exist=have_store, next=nxt, error="; ".join(errors) or None, **hook, **info)


if __name__ == "__main__":
    main()
