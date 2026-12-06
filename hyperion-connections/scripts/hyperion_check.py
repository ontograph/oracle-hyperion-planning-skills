#!/usr/bin/env python3
"""Check what the Hyperion skills need on this computer and print a fix for every missing piece. Standard library only.
Started by check.sh / check.cmd (next to this file), which first find a Python 3.9+; install.py uses the same checks.

  hyperion_check.py                 # Python, modules (ssl, zlib, pyexpat, sqlite3, tkinter, curses), API clients, third-party packages
  hyperion_check.py --install ...   # run install.py from the skills source folder with the remaining arguments
Last line:  RESULT {json}.  Exit: 0 ok, 2 problem.
"""
import hashlib
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.realpath(__file__))
WIN, MAC = os.name == "nt", sys.platform == "darwin"
PY = "py -3" if WIN else "python3"
MIN = (3, 9)

sys.path.insert(0, HERE)
import hyperion_conn as H                                      # noqa: E402  store folder, API folder, vendor folder rules


def skills_source():
    """The skills source folder (has install.py, requirements.txt, wheels/): HYPERION_SKILLS_SRC, <this skill>/../.. (skills
    used in place or linked), or install.json 'skills_source' (skills copied by install.py). None if not found."""
    cands = [os.environ.get("HYPERION_SKILLS_SRC"), os.path.normpath(os.path.join(HERE, os.pardir, os.pardir))]
    try:
        with open(H.INSTALL_INFO, encoding="utf-8") as f:
            cands.append(json.load(f).get("skills_source"))
    except (OSError, ValueError):
        pass
    for c in cands:
        if c and os.path.isfile(os.path.join(c, "install.py")):
            return c
    return None


SOURCE = skills_source()
WHEELS = os.path.join(SOURCE, "wheels") if SOURCE else None
REQUIREMENTS = os.path.join(SOURCE, "requirements.txt") if SOURCE else None


def set_source(folder):
    global SOURCE, WHEELS, REQUIREMENTS
    SOURCE, WHEELS, REQUIREMENTS = folder, os.path.join(folder, "wheels"), os.path.join(folder, "requirements.txt")


def linux_pkg(rpm, deb):
    """Install command for the Linux family in use (RHEL/Oracle Linux/Fedora: dnf/yum; Debian/Ubuntu: apt)."""
    if shutil.which("apt-get"):
        return f"sudo apt-get install {deb}"
    if shutil.which("dnf"):
        return f"sudo dnf install {rpm}"
    return f"sudo yum install {rpm}  (Debian/Ubuntu: sudo apt-get install {deb})"


def fix(item):
    """How to fix a missing piece on this operating system."""
    if item == "python":
        return ("Windows: winget install -e --id Python.Python.3.12  (or python.org: tick 'Add python.exe to PATH');  "
                "macOS: brew install python@3.12  (or the python.org installer);  Linux: your distribution's python3.9+ package")
    if item == "sqlite3":
        if WIN or MAC:
            return "this Python build has no 'sqlite3' module: reinstall Python from python.org (the official installers include it)"
        return ("this Python was built without 'sqlite3': install the -devel/-dev package (sqlite-devel / libsqlite3-dev) and rebuild it, "
                "or use the distribution's python3 package")
    if item in ("ssl", "zlib", "pyexpat"):
        if WIN or MAC:
            return f"this Python build has no '{item}' module: reinstall Python from python.org (the official installers include it)"
        return (f"this Python was built without '{item}': install the -devel/-dev packages (openssl-devel zlib-devel expat-devel / "
                f"libssl-dev zlib1g-dev libexpat1-dev) and rebuild it, or use the distribution's python3 package")
    if item == "tkinter":
        if WIN:
            return "run the Python installer again -> Modify -> tick 'tcl/tk and IDLE' (only the 'gui' window needs it)"
        if MAC:
            return "brew install python-tk@3.12 (Homebrew Python) or use the python.org installer, which includes Tk (only 'gui' needs it)"
        return linux_pkg("python3-tkinter", "python3-tk") + "  (only the 'gui' window needs it; 'ui' and the skills work without)"
    if item == "curses":
        return "not available on Windows: use the window instead ('hyperion_conn.py gui')"
    if item == "scrypt":
        return "optional: without it the vault uses PBKDF2-SHA256, which is also safe; Python builds linked with OpenSSL 1.1+ have scrypt"
    if item == "pip":
        if WIN or MAC:
            return f"{PY} -m ensurepip --upgrade"
        return f"{PY} -m ensurepip --upgrade  (Debian/Ubuntu: {linux_pkg('python3-pip', 'python3-pip')})"
    if item == "api":
        return "copy the whole _wrk folder (api/ and skills/ side by side) and run install.py, or set HYPERION_API_PY"
    if item == "source":
        return "run install.py from the copied _wrk/skills folder (it records the folder), or set HYPERION_SKILLS_SRC"
    if item == "wheel":
        return ("put the .whl file into skills/wheels/: on a computer with internet run "
                f"'{PY} install.py --download-wheels' (add --platform win_amd64 / macosx_11_0_arm64 / manylinux2014_x86_64 "
                "and --python-version 3.12 to fetch for another computer), then copy wheels/ here")
    return ""


# ---------- third-party wheels ----------

def norm(name):
    return re.sub(r"[-_.]+", "_", name).lower()


def requirements():
    """[(name, version or None)] from requirements.txt: 'name' or 'name==version' per line; # comments."""
    out = []
    try:
        with open(REQUIREMENTS, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except (OSError, TypeError):
        return out
    for line in lines:
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:==\s*([^\s;]+))?\s*$", line)
        if not m:
            raise SystemExit(f"requirements.txt: only 'name' or 'name==version' is supported here: {line!r}")
        out.append((m.group(1), m.group(2)))
    return out


def vendor_dir(store):
    return os.path.join(store, "site-packages", "py%d%d" % sys.version_info[:2])


def installed(vendor):
    """{normalized name: version} of the packages installed into the vendor folder."""
    from importlib import metadata
    return {norm(d.metadata["Name"]): d.version for d in metadata.distributions(path=[vendor]) if d.metadata["Name"]}


def platform_tags():
    if WIN:
        return ["win_amd64"] if sys.maxsize > 2**32 else ["win32"]
    if MAC:
        return ["macosx"]
    return ["manylinux", "linux_x86_64" if os.uname().machine == "x86_64" else "linux_" + os.uname().machine]


def wheel_for(name, version):
    """Best wheel in wheels/ for a requirement: the exact version if pinned; pure-python (none-any) or this platform."""
    if not WHEELS or not os.path.isdir(WHEELS):
        return None
    tags = platform_tags()
    hits = []
    for f in os.listdir(WHEELS):
        m = re.match(r"^(.+?)-([^-]+)(?:-\d[^-]*)?-([^-]+)-([^-]+)-([^-]+)\.whl$", f)
        if not m or norm(m.group(1)) != norm(name) or (version and m.group(2) != version):
            continue
        plat = m.group(5)
        pure = plat == "any"
        if pure or any(t in plat for t in tags):
            hits.append((pure, f))
    return os.path.join(WHEELS, sorted(hits)[0][1]) if hits else None   # platform wheel before pure one


def has_pip():
    return subprocess.run([sys.executable, "-m", "pip", "--version"], capture_output=True).returncode == 0


def install_wheel(path, vendor):
    """pip from the local wheel (no index), or, without pip, unzip a pure-python wheel (a wheel is a zip of the package)."""
    os.makedirs(vendor, exist_ok=True)
    if has_pip():
        r = subprocess.run([sys.executable, "-m", "pip", "install", "--no-index", "--find-links", WHEELS, "--target", vendor,
                            "--upgrade", "--no-warn-script-location", path], capture_output=True, text=True)
        return "installed with pip" if r.returncode == 0 else "pip failed: " + (r.stderr or r.stdout).strip()[-300:]
    if not path.endswith("-none-any.whl"):
        return "pip is missing and this wheel is not pure python; " + fix("pip")
    base = os.path.realpath(vendor)
    with zipfile.ZipFile(path) as z:
        for n in z.namelist():
            t = os.path.realpath(os.path.join(base, n))
            if os.path.commonpath([base, t]) != base:
                return f"unsafe path {n!r} in wheel, not installed"
        z.extractall(base)
    return "installed (unzipped, pure python)"


# ---------- checks ----------

def checks(api, store):
    """Return (lines, problems, warnings): lines are printed 'OK ...' / 'MISSING ... fix' / 'OPTIONAL ... fix'."""
    rows, problems, warnings = [], [], []

    def row(ok, what, item=None, required=True):
        if ok:
            rows.append(f"OK       {what}")
            return
        msg = f"{what}: {fix(item)}" if item else what
        rows.append(("MISSING  " if required else "OPTIONAL ") + msg)
        (problems if required else warnings).append(msg)

    row(sys.version_info >= MIN, "Python %d.%d.%d (%s)" % (*sys.version_info[:3], sys.executable), "python")
    for mod in ("ssl", "zlib", "pyexpat", "sqlite3"):
        try:
            importlib.import_module(mod)
            row(True, f"module {mod}")
        except ImportError:
            row(False, f"module {mod}", mod)
    row(hasattr(hashlib, "scrypt"), "hashlib.scrypt (vault key)", "scrypt", required=False)
    try:
        import tkinter                                         # noqa: F401
        row(True, "tkinter (gui window)")
    except ImportError:
        row(False, "tkinter (gui window)", "tkinter", required=False)
    if not WIN:
        try:
            import curses                                      # noqa: F401
            row(True, "curses (terminal ui)")
        except ImportError:
            row(False, "curses (terminal ui)", "curses", required=False)
    row(os.path.isfile(os.path.join(api, "hyperion_sv.py")), f"API clients in {api}", "api")

    if not SOURCE:
        row(False, "skills source folder (install.py, wheels/) not found; third-party packages not checked", "source", required=False)
        return rows, problems, warnings
    reqs = requirements()
    if not reqs:
        rows.append("OK       third-party packages: none needed (requirements.txt is empty)")
        return rows, problems, warnings
    have = installed(vendor_dir(store)) if os.path.isdir(vendor_dir(store)) else {}
    for name, ver in reqs:
        got = have.get(norm(name))
        label = name + (f"=={ver}" if ver else "")
        if got and (not ver or got == ver):
            row(True, f"package {label} ({got})")
        elif wheel_for(name, ver):
            row(False, f"package {label}: wheel present, not installed yet -> run check with --install (or install.py)")
        else:
            row(False, f"package {label}: no wheel in {WHEELS}", "wheel")
    if not has_pip():
        row(False, "pip (needed only for non-pure-python wheels)", "pip", required=False)
    return rows, problems, warnings


def info():
    return {"python": "%d.%d.%d" % sys.version_info[:3], "executable": sys.executable, "platform": sys.platform,
            "api_python": H.API, "store": H.DIR, "skills_source": SOURCE}


def main():
    args = sys.argv[1:]
    if "--install" in args:
        args.remove("--install")
        if not SOURCE:
            print("RESULT " + json.dumps({"ok": False, "error": "install.py not found", "fix": fix("source")}))
            sys.exit(2)
        sys.exit(subprocess.run([sys.executable, os.path.join(SOURCE, "install.py")] + args).returncode)
    rows, problems, warnings = checks(H.API, H.DIR)
    for r in rows:
        print(r)
    res = dict(info(), warnings=warnings, ok=not problems)
    if problems:
        res["error"] = "; ".join(problems)
    print("RESULT " + json.dumps(res, ensure_ascii=False))
    sys.exit(2 if problems else 0)


if __name__ == "__main__":
    main()
