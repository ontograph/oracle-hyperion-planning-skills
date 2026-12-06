#!/usr/bin/env python3
"""Hyperion connection manager: named connections (URL, release, user, ENCRYPTED password) per environment (dev/test/prod) and
role (user/developer/admin). Every Hyperion skill takes its connection from here. Standard library only.

  hyperion_conn.py list [--env dev]                      # all connections (passwords are never shown)
  hyperion_conn.py show NAME
  hyperion_conn.py add NAME --env dev --role admin --url https://EPM-HOST:19000 --user admin [--release 11.1.2.4] [--description TEXT] [--default]
  hyperion_conn.py edit NAME [--env ..] [--role ..] [--url ..] [--user ..] [--release ..] [--description ..] [--rename NEW] [--sv-url ..] ...
  hyperion_conn.py password NAME                          # asks for the password (no echo) - run it in YOUR terminal
  hyperion_conn.py password NAME --from-env VAR           # take it once from an environment variable (e.g. SVPW)
  hyperion_conn.py default NAME | remove NAME --yes
  hyperion_conn.py test NAME|--all                        # login check per service (Smart View, XMLA, REST, LCM[, Essbase REST])
  hyperion_conn.py explore NAME [--app APP]               # applications -> cubes / plan types, forms
  hyperion_conn.py ui                                     # full-screen manager (create, view, edit, test, explore) - YOUR terminal
  hyperion_conn.py gui                                    # window (tkinter) - Windows, macOS, Linux (X display)

Storage: connections.json in a per-user folder - Linux ~/.config/hyperion (dir 700, file 600), macOS ~/Library/Application
Support/Hyperion (700/600), Windows %APPDATA%\\Hyperion (profile ACL); HYPERION_CONN_DIR overrides the folder.
Passwords: encrypted per connection (scrypt/PBKDF2 key, HMAC-SHA256 counter-mode stream, HMAC-SHA256 tag bound to the name).
Key: HYPERION_VAULT_KEY (passphrase, if set when the vault is created) or the key file vault.key (600) next to the store.
A copied connections.json is useless without the key; anyone who can read both the store and the key as this OS user can decrypt.
The last line printed by every command except ui is:  RESULT {json}.  Exit: 0 ok, 2 setup/usage, 3 not found, 4 server error.
"""
import argparse
import base64
import datetime
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import tempfile

if sys.version_info < (3, 9):                                  # every skill imports this module first
    print('RESULT {"ok": false, "error": "Python 3.9 or newer is needed (found %d.%d)"}' % sys.version_info[:2])
    sys.exit(2)
for _stream in (sys.stdout, sys.stderr):                       # Windows consoles/pipes default to cp1252: names like
    try:                                                       # "Prévision" must not crash a RESULT line
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

HERE = os.path.dirname(os.path.realpath(__file__))           # realpath: the skill is usually reached through a symlink
# API clients: HYPERION_API_PY, else <_wrk>/api/python next to <_wrk>/skills (works wherever the _wrk folder is copied)
IS_POSIX = os.name == "posix"


def default_dir():
    """Per-user folder: Windows %APPDATA%\\Hyperion, macOS ~/Library/Application Support/Hyperion, else ~/.config/hyperion."""
    if os.name == "nt":
        return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "Hyperion")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/Hyperion")
    return os.path.expanduser("~/.config/hyperion")


DIR = os.path.expanduser(os.environ.get("HYPERION_CONN_DIR") or default_dir())
STORE = os.path.join(DIR, "connections.json")
KEYFILE = os.path.join(DIR, "vault.key")
INSTALL_INFO = os.path.join(DIR, "install.json")          # written by skills/install.py: {"api_python": "<path>"}
# third-party packages installed by install.py from skills/wheels (per Python version); appended, so the stdlib always wins
VENDOR = os.path.join(DIR, "site-packages", "py%d%d" % sys.version_info[:2])
if os.path.isdir(VENDOR) and VENDOR not in sys.path:
    sys.path.append(VENDOR)


def find_api():
    """Folder of the Hyperion API clients (hyperion_sv.py ...):
    1. HYPERION_API_PY; 2. <_wrk>/api/python next to <_wrk>/skills (skills linked or used in place);
    3. install.json in the store folder (skills COPIED into ~/.claude/skills by install.py). The first that exists wins."""
    cands = [os.environ.get("HYPERION_API_PY"),
             os.path.normpath(os.path.join(HERE, os.pardir, os.pardir, os.pardir, "api", "python"))]
    try:
        with open(INSTALL_INFO, encoding="utf-8") as f:
            cands.append(json.load(f).get("api_python"))
    except (OSError, ValueError):
        pass
    for c in cands:
        if c and os.path.isfile(os.path.join(c, "hyperion_sv.py")):
            return c
    return cands[1]                                         # not found: the clients' import error names this folder


API = find_api()

ENVS = ("dev", "test", "prod")
ROLES = ("user", "developer", "admin")
RELEASES = ("11.1.2.4", "11.2")
# what each skill needs -> roles allowed (all skills are read-only; exports need LCM rights on the server)
NEEDS = {"data": set(ROLES), "export": {"developer", "admin"}, "any": set(ROLES)}
FIELDS = ("env", "role", "release", "url", "user", "description",
          "sv_url", "xmla_url", "planning_url", "lcm_url", "essbase_rest_url", "sv_server", "xmla_datasource")
OVERRIDES = {"sv_url": "SV_URL", "xmla_url": "XMLA_URL", "planning_url": "PLANNING_URL", "lcm_url": "LCM_URL",
             "essbase_rest_url": "ESSBASE_REST_URL", "sv_server": "SV_SERVER", "xmla_datasource": "XMLA_DATASOURCE"}
# every variable apply() owns: cleared first so nothing leaks from the shell or from another connection
OWNED_ENV = ("HYPERION_URL", "HYPERION_RELEASE", "SVPW", "XMLA_PW", "ESSBASE_PW", "SV_USER", "LCM_USER", "PLANNING_USER",
             "XMLA_USER", "ESSBASE_USER", "PLANNING_REST_VERSION") + tuple(OVERRIDES.values())


class ConnError(Exception):
    def __init__(self, message, code=2, **extra):
        super().__init__(message)
        self.code, self.extra = code, extra


# ------------------------------------------------------------------ crypto (stdlib only)
def _b64(b):
    return base64.b64encode(b).decode("ascii")


def _unb64(s):
    return base64.b64decode(s.encode("ascii"))


def _kdf(secret, salt):
    try:
        return hashlib.scrypt(secret, salt=salt, n=2 ** 15, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=64), "scrypt"
    except (AttributeError, ValueError):
        return hashlib.pbkdf2_hmac("sha256", secret, salt, 600_000, dklen=64), "pbkdf2"


class Vault:
    """Encrypts/decrypts the passwords of one store. header = store["vault"] = {mode, kdf, salt, check}."""

    def __init__(self, header, create=False):
        self.header = header
        if create:
            header.update(mode="passphrase" if os.environ.get("HYPERION_VAULT_KEY") else "keyfile",
                          salt=_b64(secrets.token_bytes(16)))
        salt = _unb64(header["salt"])
        if header["mode"] == "passphrase":
            pp = os.environ.get("HYPERION_VAULT_KEY")
            if not pp:
                raise ConnError("the password vault is locked with a passphrase: set HYPERION_VAULT_KEY in the shell that "
                                "starts Claude Code (or the terminal running the manager)")
            master, kdf = _kdf(pp.encode("utf-8"), salt)
        else:
            master, kdf = _kdf(self._keyfile(create), salt)
        header["kdf"] = kdf
        self.enc, self.mac = master[:32], master[32:]
        check = _b64(hmac.new(self.mac, b"hyperion-vault-check", hashlib.sha256).digest())
        if create or "check" not in header:
            header["check"] = check
        elif not hmac.compare_digest(check, header["check"]):
            raise ConnError("wrong vault key: HYPERION_VAULT_KEY (or vault.key) does not match this store")

    @staticmethod
    def _keyfile(create):
        if not os.path.exists(KEYFILE):
            if not create:
                raise ConnError(f"vault key file {KEYFILE} is missing: stored passwords cannot be decrypted; set them again")
            _write_private(KEYFILE, _b64(secrets.token_bytes(32)) + "\n")
        _check_private(KEYFILE)
        with open(KEYFILE, encoding="ascii") as f:
            return f.read().strip().encode("ascii")

    def _stream(self, nonce, n):
        out, i = bytearray(), 0
        while len(out) < n:
            out += hmac.new(self.enc, nonce + i.to_bytes(8, "big"), hashlib.sha256).digest()
            i += 1
        return bytes(out[:n])

    def encrypt(self, text, aad):
        nonce, pt = secrets.token_bytes(16), text.encode("utf-8")
        ct = bytes(a ^ b for a, b in zip(pt, self._stream(nonce, len(pt))))
        tag = hmac.new(self.mac, nonce + aad.encode("utf-8") + b"\0" + ct, hashlib.sha256).digest()
        return {"n": _b64(nonce), "c": _b64(ct), "t": _b64(tag)}

    def decrypt(self, blob, aad):
        nonce, ct, tag = _unb64(blob["n"]), _unb64(blob["c"]), _unb64(blob["t"])
        want = hmac.new(self.mac, nonce + aad.encode("utf-8") + b"\0" + ct, hashlib.sha256).digest()
        if not hmac.compare_digest(want, tag):
            raise ConnError(f"stored password of {aad!r} failed its integrity check (tampered, or a different vault key)")
        return bytes(a ^ b for a, b in zip(ct, self._stream(nonce, len(ct)))).decode("utf-8")


# ------------------------------------------------------------------ store
def _write_private(path, text):
    """Atomic write, owner-only. POSIX: dir 700 / file 600. Windows: the per-user profile folder's ACL protects it
    (mkstemp creates the file for the current user only)."""
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    if IS_POSIX:
        os.chmod(os.path.dirname(path), 0o700)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp_")
    try:
        if IS_POSIX:
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _check_private(path):
    if not IS_POSIX:                                    # Windows has no POSIX modes; the profile folder's ACL applies
        return
    mode = os.stat(path).st_mode & 0o777
    if mode & 0o077:
        raise ConnError(f"{path} is readable by other users (mode {oct(mode)}); run: chmod 600 {path}")


def load():
    if not os.path.exists(STORE):
        return {"version": 1, "default": None, "connections": {}}
    _check_private(STORE)
    with open(STORE, encoding="utf-8") as f:
        return json.load(f)


def save(store):
    _write_private(STORE, json.dumps(store, indent=1, ensure_ascii=False) + "\n")


def vault(store):
    if "vault" not in store:
        store["vault"] = {}
        return Vault(store["vault"], create=True)
    return Vault(store["vault"])


def find(store, name):
    """Exact name (case-insensitive); else an environment name (dev/test/prod) that has exactly one connection."""
    conns = store["connections"]
    if not conns:
        raise ConnError("no Hyperion connections are stored yet; create one with the hyperion-connections skill, the "
                        "window `hyperion_conn.py gui` (Windows, macOS, Linux) or `hyperion_conn.py ui`", code=3)
    if name:
        hit = [n for n in conns if n.lower() == name.lower()]
        if not hit:
            by_env = [n for n, c in conns.items() if c["env"] == name.lower()]
            if len(by_env) == 1:
                hit = by_env
            elif len(by_env) > 1:
                raise ConnError(f"{name!r} has several connections; name one", code=3, choices=by_env)
        if not hit:
            raise ConnError(f"connection {name!r} not found", code=3, choices=sorted(conns))
        return hit[0]
    name = os.environ.get("HYPERION_CONN") or store.get("default")
    if name:
        return find(store, name)
    if len(conns) == 1:
        return next(iter(conns))
    raise ConnError("several connections and no default; pass --conn NAME", code=3, choices=sorted(conns))


def label(name, c):
    """'DEV (connection dev-admin, role admin)' - what every answer starts with."""
    return f"{c['env'].upper()} (connection {name}, role {c['role']})"


def public(name, c, store=None):
    d = {"name": name, **{k: c.get(k) for k in FIELDS if c.get(k) not in (None, "")}}
    d["password"] = "stored" if c.get("password") else "missing"
    if store is not None:
        d["default"] = store.get("default") == name
    return d


# ------------------------------------------------------------------ used by the skills
def use(name=None, need="any"):
    """Pick a connection, check its role, put its URL/user/password into os.environ for the API clients.
    Returns (name, connection_dict_without_secret, source_label). Raises ConnError."""
    store = load()
    name = find(store, name)
    c = store["connections"][name]
    if c["role"] not in NEEDS[need]:
        ok = [n for n, x in store["connections"].items() if x["role"] in NEEDS[need] and x["env"] == c["env"]]
        raise ConnError(f"connection {name} has role {c['role']}; this needs role {' or '.join(sorted(NEEDS[need]))}",
                        code=2, choices=ok)
    if not c.get("password"):
        raise ConnError(f"connection {name} has no stored password. The user must set it in their own terminal: "
                        f"hyperion_conn.py password {name}  (or the ui). Never ask for it in chat.", code=2)
    pw = vault(store).decrypt(c["password"], name)
    for k in OWNED_ENV:
        os.environ.pop(k, None)
    os.environ.update(HYPERION_URL=c["url"].rstrip("/"), HYPERION_RELEASE=c.get("release", "11.1.2.4"), SVPW=pw)
    for k in ("SV_USER", "LCM_USER", "PLANNING_USER", "XMLA_USER", "ESSBASE_USER"):
        os.environ[k] = c["user"]
    for field, var in OVERRIDES.items():
        if c.get(field):
            os.environ[var] = c[field]
    return name, public(name, c), label(name, c)


def take_conn_arg(argv):
    """Remove '--conn NAME' / '--conn=NAME' from argv (any position) and return NAME or None."""
    for i, a in enumerate(list(argv)):
        if a == "--conn" and i + 1 < len(argv):
            name = argv[i + 1]
            del argv[i:i + 2]
            return name
        if a.startswith("--conn="):
            del argv[i]
            return a.split("=", 1)[1]
    return None


# ------------------------------------------------------------------ test / explore (read-only calls)
def _clients():
    if API not in sys.path:
        sys.path.insert(0, API)
    import hyperion_sv, hyperion_xmla, hyperion_planning_rest, hyperion_lcm  # noqa: E401
    return hyperion_sv, hyperion_xmla, hyperion_planning_rest, hyperion_lcm


def test(name):
    """Log in to every service of the connection with one read-only call each. Returns [{service, ok, detail}]."""
    name, c, src = use(name)
    sv, xm, rest, lcm = _clients()
    checks = []

    def run(service, fn):
        try:
            checks.append({"service": service, "ok": True, "detail": fn()})
        except Exception as e:                                          # report every failure, keep testing
            checks.append({"service": service, "ok": False, "detail": f"{type(e).__name__}: {str(e)[:200]}"})

    def smartview():
        with sv.SmartView() as s:
            return "applications: " + ", ".join(s.applications())

    def xmla():
        return "catalogs: " + ", ".join(r.get("CATALOG_NAME", "?") for r in xm.Xmla(retries=0).catalogs())

    def planning_rest():
        return "versions: " + ", ".join(v["version"] for v in rest.PlanningRest(retries=0).versions())

    def lcm_logon():
        lcm.LcmHttp(retries=0).logon()
        return "Shared Services logon ok"

    run("Smart View", smartview)
    run("XMLA", xmla)
    run("Planning REST", planning_rest)
    if c["role"] in NEEDS["export"]:
        run("LCM (Shared Services)", lcm_logon)
    if c.get("release") == "11.2":
        import hyperion_essbase_rest as er
        run("Essbase 21c REST", lambda: "Essbase " + er.EssbaseRest(retries=0).about().get("version", "?"))
    return name, src, checks


def explore(name, app=None):
    """Applications -> plan types / cubes (Smart View + XMLA) and data forms (count + first names)."""
    name, c, src = use(name)
    sv, xm, _, _ = _clients()
    tree = []
    with sv.SmartView() as s:
        apps = s.applications()
        if app:
            if app not in apps:
                raise ConnError(f"application {app!r} not found", code=3, applications=apps)
            apps = [app]
        for a in apps:
            s.open_application(a)
            cubes = s.cubes()
            forms = []
            try:
                if cubes:
                    s.open_cube(cubes[0])
                forms = [f["name"] for _, f in s.walk_forms("/")]
            except Exception as e:                                      # explore what can be explored
                forms = [f"(forms not readable: {str(e)[:80]})"]
            try:
                xcubes = [r.get("CUBE_NAME", "").split(".", 1)[-1] for r in xm.Xmla(retries=0).cubes(a)]
            except Exception as e:
                xcubes = [f"(XMLA: {str(e)[:80]})"]
            tree.append({"application": a, "plan_types": cubes, "essbase_cubes": xcubes, "forms": len(forms), "first_forms": forms[:10]})
    return name, src, tree


# ------------------------------------------------------------------ CLI
def result(code, **kw):
    kw["ok"] = code == 0
    print("RESULT " + json.dumps(kw, ensure_ascii=False, default=str))
    sys.exit(code)


def _validate(c):
    if c.get("env") not in ENVS:
        raise ConnError(f"env must be one of {ENVS}")
    if c.get("role") not in ROLES:
        raise ConnError(f"role must be one of {ROLES}")
    if c.get("release", "11.1.2.4") not in RELEASES:
        raise ConnError(f"release must be one of {RELEASES}")
    if not re.match(r"^https?://[^/\s]+", c.get("url") or ""):
        raise ConnError("url must look like http://host:port (the web server gate, e.g. https://EPM-HOST:19000)")
    if not c.get("user"):
        raise ConnError("user is required")


def _name_ok(name):
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,40}$", name or ""):
        raise ConnError("connection names: letters, digits, '-', '_', '.' (max 41), e.g. dev-admin, prod-user")


def upsert(store, name, values, old_name=None):
    """Create or change a connection (values = FIELDS subset). Rename re-encrypts the password (it is bound to the name)."""
    _name_ok(name)
    conns = store["connections"]
    if old_name and old_name != name and name in conns:
        raise ConnError(f"connection {name!r} exists already")
    c = dict(conns.get(old_name or name, {}))
    c.update({k: v for k, v in values.items() if k in FIELDS and v is not None})
    c.setdefault("release", "11.1.2.4")
    c["url"] = (c.get("url") or "").rstrip("/")
    _validate(c)
    if old_name and old_name != name:
        if c.get("password"):
            v = vault(store)
            c["password"] = v.encrypt(v.decrypt(c["password"], old_name), name)
        del conns[old_name]
        if store.get("default") == old_name:
            store["default"] = name
    c["changed"] = datetime.datetime.now().isoformat(timespec="seconds")
    conns[name] = c
    return c


def set_password(store, name, pw):
    if not pw:
        raise ConnError("empty password")
    store["connections"][name]["password"] = vault(store).encrypt(pw, name)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("list"); s.add_argument("--env", choices=ENVS)
    s = sub.add_parser("show"); s.add_argument("name")
    for cmd in ("add", "edit"):
        s = sub.add_parser(cmd); s.add_argument("name")
        req = cmd == "add"
        s.add_argument("--env", choices=ENVS, required=req); s.add_argument("--role", choices=ROLES, required=req)
        s.add_argument("--url", required=req, help="web server gate, e.g. https://EPM-HOST:19000")
        s.add_argument("--user", required=req); s.add_argument("--release", choices=RELEASES)
        s.add_argument("--description")
        for f in OVERRIDES:
            s.add_argument("--" + f.replace("_", "-"))
        s.add_argument("--default", action="store_true")
        if cmd == "edit":
            s.add_argument("--rename")
    s = sub.add_parser("password"); s.add_argument("name"); s.add_argument("--from-env", metavar="VAR")
    s = sub.add_parser("default"); s.add_argument("name")
    s = sub.add_parser("remove"); s.add_argument("name"); s.add_argument("--yes", action="store_true")
    s = sub.add_parser("test"); s.add_argument("name", nargs="?"); s.add_argument("--all", action="store_true")
    s = sub.add_parser("explore"); s.add_argument("name", nargs="?"); s.add_argument("--app")
    sub.add_parser("ui")
    sub.add_parser("gui")
    try:
        a = ap.parse_args()
    except SystemExit as e:
        if e.code:
            result(2, error="bad arguments (see usage above)")
        raise
    try:
        if a.cmd == "gui":
            from hyperion_conn_gui import run_gui
            return run_gui()
        if a.cmd == "ui":
            try:
                import curses  # noqa: F401  (not shipped with Python on Windows)
            except ImportError:
                raise ConnError("the terminal ui needs curses, which Windows Python lacks: use  hyperion_conn.py gui")
            from hyperion_conn_ui import run_ui
            return run_ui()
        store = load()
        conns = store["connections"]
        if a.cmd == "list":
            rows = [public(n, c, store) for n, c in sorted(conns.items(), key=lambda x: (ENVS.index(x[1]["env"]), x[0]))
                    if not a.env or c["env"] == a.env]
            for r in rows:
                print(f"{'*' if r['default'] else ' '} {r['name']:20} {r['env']:5} {r['role']:9} {r.get('release', ''):9} "
                      f"{r['url']:32} {r['user']:12} password {r['password']}")
            result(0, count=len(rows), connections=rows, default=store.get("default"))
        if a.cmd == "show":
            n = find(store, a.name)
            result(0, connection=public(n, conns[n], store), source=label(n, conns[n]))
        if a.cmd in ("add", "edit"):
            if a.cmd == "add" and a.name in conns:
                raise ConnError(f"connection {a.name!r} exists already; use edit")
            old = find(store, a.name) if a.cmd == "edit" else None
            vals = {k: getattr(a, k, None) for k in FIELDS}
            new = (a.rename or old) if a.cmd == "edit" else a.name
            c = upsert(store, new, vals, old_name=old)
            if a.default or not store.get("default"):
                store["default"] = new
            save(store)
            msg = None if c.get("password") else (f"no password stored yet: the user runs  hyperion_conn.py password {new}  "
                                                  "in their own terminal (or the ui)")
            result(0, saved=public(new, c, store), next_step=msg)
        if a.cmd == "password":
            n = find(store, a.name)
            if a.from_env:
                pw = os.environ.get(a.from_env)
                if not pw:
                    raise ConnError(f"environment variable {a.from_env} is empty")
            else:
                if not sys.stdin.isatty():
                    raise ConnError("needs a terminal for the hidden prompt: the user runs this command in their own terminal")
                pw = getpass.getpass(f"password for {n} ({conns[n]['user']} @ {conns[n]['url']}): ")
                if pw != getpass.getpass("again: "):
                    raise ConnError("the two entries differ; nothing stored")
            set_password(store, n, pw)
            save(store)
            result(0, connection=n, password="stored (encrypted)", vault=store["vault"]["mode"])
        if a.cmd == "default":
            n = find(store, a.name)
            store["default"] = n
            save(store)
            result(0, default=n)
        if a.cmd == "remove":
            n = find(store, a.name)
            if not a.yes:
                raise ConnError(f"add --yes to remove connection {n} (its stored password is deleted too)")
            del conns[n]
            if store.get("default") == n:
                store["default"] = None
            save(store)
            result(0, removed=n)
        if a.cmd == "test":
            names = sorted(conns) if a.all else [find(store, a.name)]
            out, bad = [], 0
            for n in names:
                try:
                    n, src, checks = test(n)
                except ConnError as e:
                    out.append({"connection": n, "source": label(n, conns[n]), "error": str(e)}); bad += 1
                    print(f"{n}: {e}")
                    continue
                for ch in checks:
                    print(f"{n:20} {'OK  ' if ch['ok'] else 'FAIL'} {ch['service']:24} {str(ch['detail'])[:90]}")
                bad += sum(not ch["ok"] for ch in checks)
                out.append({"connection": n, "source": src, "checks": checks})
            result(0 if not bad else 4, tested=out, failures=bad)
        if a.cmd == "explore":
            n, src, tree = explore(a.name, a.app)
            for t in tree:
                print(f"{t['application']}: plan types {t['plan_types']}, Essbase cubes {t['essbase_cubes']}, {t['forms']} forms")
            result(0, source=src, applications=tree)
    except ConnError as e:
        result(e.code, error=str(e), **e.extra)
    except (OSError, ValueError, KeyError) as e:
        result(4, error=f"{type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
