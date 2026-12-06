#!/usr/bin/env python3
"""Export objects (forms, rules, dimensions, smart lists, security, ...) from a Hyperion Planning application to a ZIP.
READ-ONLY on the server: it only lists and exports (HspLCMServlet directory/beginExport/doExport/endExport). It has no import.

  planning_export.py list   --app Vision [--path "/Global Artifacts"] [--type "Data Form"]
  planning_export.py export --app Vision --all [--out DIR] [--unzip]
  planning_export.py export --app Vision --path "/Global Artifacts/Smart Lists" --type "Smart List" --unzip

Connection: --conn NAME (or dev/test/prod) from the connection manager (hyperion-connections); role developer or admin. Optional:
HYPERION_API_PY (folder of hyperion_planning_lcm.py, default: api/python next to the skills folder, see hyperion_conn.find_api).
The last line printed is always:  RESULT {json}
Exit codes: 0 ok, 2 setup problem (connection/password/role, client not found, bad arguments), 3 nothing matched, 4 server/network error.
"""
import argparse
import collections
import datetime
import json
import os
import sys
import zipfile

_SKILLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))   # <_wrk>/skills
sys.path.insert(0, os.path.join(_SKILLS, "hyperion-connections", "scripts"))
import hyperion_conn                                                      # stored connections (URL, user, encrypted password)
API = hyperion_conn.API                                                   # API clients: HYPERION_API_PY, the _wrk layout or install.json
CONN_ARG = hyperion_conn.take_conn_arg(sys.argv)                           # --conn NAME|dev|test|prod, any position
SOURCE = None
DEFAULT_EXCLUDE = ["Essbase Data"]          # the server returns no file for these (verified), so an import would fail on them


def result(code, **kw):
    if SOURCE:
        kw = {"source": SOURCE, **kw}                                 # every answer names where the data came from
    kw["ok"] = code == 0
    print("RESULT " + json.dumps(kw, ensure_ascii=False))
    sys.exit(code)


def safe_unzip(zip_path, dest):
    """Extract without letting an entry escape dest (.., absolute paths). Returns the number of files."""
    base = os.path.realpath(dest)
    n = 0
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            target = os.path.realpath(os.path.join(base, *[p for p in info.filename.split("/") if p]))
            if os.path.commonpath([base, target]) != base:
                raise ValueError(f"unsafe path in ZIP: {info.filename!r}")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(info) as src, open(target, "wb") as out:
                out.write(src.read())
            n += 1
    return n


def select(rows, paths, types, exclude, resource_entries):
    arts = []
    for pref in (paths or [None]):
        arts += resource_entries(rows, pref)
    seen, out = set(), []
    for a in arts:                                       # overlapping --path values must not duplicate objects
        key = (a["parent_path"], a["display_name"], a["type"])
        if key in seen:
            continue
        seen.add(key)
        if types and a["type"] not in types:
            continue
        if a["type"] in exclude:
            continue
        out.append(a)
    return out


def main():
    global SOURCE
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("list", "export"):
        s = sub.add_parser(name)
        s.add_argument("--app", required=True, help="Planning application, exact name (e.g. Vision)")
        s.add_argument("--path", action="append", default=[], help="folder; everything below it (repeatable)")
        s.add_argument("--type", action="append", default=[], help="only this object type (repeatable), e.g. 'Data Form'")
        s.add_argument("--exclude", action="append", default=None, help="skip this type (repeatable; default: Essbase Data)")
        if name == "export":
            s.add_argument("--all", action="store_true", help="every object of the application")
            s.add_argument("--out", help="output folder (default ./hyperion_exports/<app>_<timestamp>)")
            s.add_argument("--unzip", action="store_true", help="also unpack the ZIP into <out>/files/")
    try:
        a = ap.parse_args()
    except SystemExit as e:
        if e.code:
            result(2, error="bad arguments (see usage above)")
        raise
    if a.cmd == "export" and not (a.all or a.path or a.type):
        result(2, error="say what to export: --all, --path FOLDER or --type TYPE")
    try:
        _, _, SOURCE = hyperion_conn.use(CONN_ARG, need="export")
    except hyperion_conn.ConnError as e:
        result(e.code, error=str(e), **e.extra)
    sys.path.insert(0, API)
    try:
        from hyperion_lcm import LcmError
        from hyperion_planning_lcm import PlanningLcm, resource_entries
    except ImportError as e:
        result(2, error=f"Hyperion client not found in {API} ({e}); set HYPERION_API_PY")
    exclude = DEFAULT_EXCLUDE if a.exclude is None else a.exclude

    try:
        p = PlanningLcm(a.app)                            # allow_write stays False: import is impossible through this client
        rows = p.listing("/", "*", True)
        arts = select(rows, a.path, a.type, exclude, resource_entries)
        counts = dict(sorted(collections.Counter(x["type"] for x in arts).items()))
        if a.cmd == "list":
            all_types = dict(sorted(collections.Counter(x["type"] for x in resource_entries(rows)).items()))
            for t, n in counts.items():
                print(f"{n:5d}  {t}")
            result(0 if arts else 3, app=a.app, objects=len(arts), types=counts,
                   all_types_in_app=all_types if not arts else None,
                   error=None if arts else "no object matched --path/--type (see all_types_in_app)")
        if not arts:
            all_types = dict(sorted(collections.Counter(x["type"] for x in resource_entries(rows)).items()))
            result(3, app=a.app, objects=0, error="no object matched --path/--type", all_types_in_app=all_types)
        out = a.out or os.path.join("hyperion_exports", f"{a.app}_{datetime.datetime.now():%Y%m%d_%H%M%S}")
        os.makedirs(out, exist_ok=True)
        zip_path = os.path.join(out, "export.zip")
        size = p.export(arts, zip_path)                   # writes .part first, renames only on success
        with open(os.path.join(out, "entries.json"), "w", encoding="utf-8") as f:
            json.dump(arts, f, indent=1, ensure_ascii=False)
        with zipfile.ZipFile(zip_path) as z:
            n_files = sum(1 for i in z.infolist() if not i.is_dir())
        unpacked = safe_unzip(zip_path, os.path.join(out, "files")) if getattr(a, "unzip", False) else None
        summary = dict(app=a.app, objects=len(arts), types=counts, zip=os.path.abspath(zip_path), bytes=size,
                       files_in_zip=n_files, object_list=os.path.abspath(os.path.join(out, "entries.json")),
                       unzipped_to=os.path.abspath(os.path.join(out, "files")) if unpacked is not None else None)
        with open(os.path.join(out, "summary.json"), "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=1, ensure_ascii=False)
        result(0, **summary)
    except LcmError as e:
        msg = str(e)
        if "application name cannot be NULL" in msg:
            msg = f"application {a.app!r} does not exist on this Planning server (names are exact, e.g. Vision, cld_hr)"
        elif "401" in msg or "logon failed" in msg or "authenticat" in msg.lower():
            msg += " (check the connection's user and password with hyperion-connections; the user needs the LCM Administrator role)"
        result(4, app=a.app, error=f"{type(e).__name__}: {msg[:400]}")
    except (OSError, ValueError, zipfile.BadZipFile) as e:
        result(4, app=a.app, error=f"{type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
