#!/usr/bin/env python3
"""Get objects out of Hyperion Shared Services LCM export packages. READ-ONLY: nothing is imported or uploaded.

  lcm_package.py packages                                   # packages in <instance>/import_export (local folder, no login)
  lcm_package.py download NAME [--out FILE]                 # fetch a package (folder or .zip) over HTTP as a ZIP (uses a stored connection: --conn NAME)
  lcm_package.py summary PACKAGE                            # applications and object counts of a package (folder or .zip)
  lcm_package.py extract PACKAGE [--out DIR] [--app FOLDER] [--match REGEX]   # copy objects out as files

Connection (download only): --conn NAME from the connection manager (hyperion-connections). Optional: EPM_ORACLE_INSTANCE,
HYPERION_API_PY (folder of hyperion_lcm.py, default: api/python next to the skills folder, see hyperion_conn.find_api).
The last line printed is always:  RESULT {json}
Exit codes: 0 ok, 2 setup problem, 3 not found / nothing matched, 4 server/network/package error.
"""
import argparse
import collections
import json
import os
import re
import sys

_SKILLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))   # <_wrk>/skills
sys.path.insert(0, os.path.join(_SKILLS, "hyperion-connections", "scripts"))
import hyperion_conn                                                      # stored connections (URL, user, encrypted password)
API = hyperion_conn.API                                                   # API clients: HYPERION_API_PY, the _wrk layout or install.json
CONN_ARG = hyperion_conn.take_conn_arg(sys.argv)                           # --conn NAME|dev|test|prod, any position
SOURCE = "local LCM package files on this server (no connection used)"


def result(code, **kw):
    if SOURCE:
        kw = {"source": SOURCE, **kw}                                 # every answer names where the data came from
    kw["ok"] = code == 0
    print("RESULT " + json.dumps(kw, ensure_ascii=False))
    sys.exit(code)


def main():
    global SOURCE
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("packages")
    s = sub.add_parser("download"); s.add_argument("name"); s.add_argument("--out")
    s = sub.add_parser("summary"); s.add_argument("package")
    s = sub.add_parser("extract"); s.add_argument("package"); s.add_argument("--out", default="lcm_extract")
    s.add_argument("--app", help="application folder inside the package, e.g. HP-HR (default: all)")
    s.add_argument("--match", help="regex on the object path below resource/, e.g. 'Data Forms/' or 'Smart Lists'")
    try:
        a = ap.parse_args()
    except SystemExit as e:
        if e.code:
            result(2, error="bad arguments (see usage above)")
        raise
    sys.path.insert(0, API)
    try:
        import hyperion_lcm as L
    except ImportError as e:
        result(2, error=f"Hyperion client not found in {API} ({e}); set HYPERION_API_PY")

    try:
        if a.cmd == "packages":
            base = os.path.join(os.environ.get("EPM_ORACLE_INSTANCE", L.DEFAULT_INSTANCE), "import_export")
            if not os.path.isdir(base):
                result(3, error=f"{base} not found (not on the Hyperion server?); ask the user for the package name and use download")
            names = sorted(n for n in os.listdir(base) if n != "msr")
            for n in names:
                print(n)
            result(0, folder=base, packages=names)

        if a.cmd == "download":
            SOURCE = None                                              # a download names its connection, not local files
            try:
                _, _, SOURCE = hyperion_conn.use(CONN_ARG, need="export")
            except hyperion_conn.ConnError as e:
                result(e.code, error=str(e), **e.extra)
            out = a.out or os.path.join("hyperion_exports", os.path.basename(a.name.rstrip("/")).removesuffix(".zip") + ".zip")
            os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
            h = L.LcmHttp()
            if not h.exists(a.name):
                result(3, name=a.name, error="no such file or folder in the LCM file system (import_export); run 'packages' on the server to see names")
            size = h.download(a.name, out)        # writes only a real ZIP; error texts raise
            result(0, name=a.name, zip=os.path.abspath(out), bytes=size)

        with L.LcmPackage(a.package) as pkg:
            apps = pkg.applications()
            if a.cmd == "summary":
                info = []
                for app in apps:
                    listing = pkg.listing(app["folder"])
                    types = collections.Counter(e["type"] for e in listing if not e["is_folder"])
                    info.append(dict(folder=app["folder"], product=app["product"], application=app["application"],
                                     files=len(pkg.resources(app["folder"])), types=dict(types.most_common())))
                    print(f"{app['folder']}: {sum(types.values())} objects, {info[-1]['files']} files")
                result(0, package=os.path.abspath(a.package), applications=info)
            # extract
            folders = [x["folder"] for x in apps]
            if a.app and a.app not in folders:
                result(3, error=f"application folder {a.app!r} not in package", folders=folders)
            if a.match:
                re.compile(a.match)
            total = {}
            for f in folders:
                if a.app and f != a.app:
                    continue
                total[f] = pkg.extract(f, a.out, a.match)     # refuses paths that would leave --out
            n = sum(total.values())
            result(0 if n else 3, out=os.path.abspath(a.out), files=total,
                   error=None if n else "nothing matched --match/--app (run summary to see types)", folders=folders)
    except L.LcmError as e:
        result(4, error=f"{type(e).__name__}: {str(e)[:400]}")
    except (OSError, ValueError, re.error) as e:
        result(4, error=f"{type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
