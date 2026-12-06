#!/usr/bin/env python3
"""Read Essbase data of a Hyperion Planning application with MDX (XMLA, Provider Services), read-only, and save it as CSV.

  mdx_query.py cubes   --app Vision                                  # cubes (plan types) of the application
  mdx_query.py dims    --app Vision --cube Plan1                     # dimensions of a cube
  mdx_query.py members --app Vision --cube Plan1 --dim Entity [--parent TD]   # children of the top member, or of --parent (name or alias)
  mdx_query.py query   --app Vision --mdx "SELECT ... FROM [Vision].[Plan1] WHERE (...)" [--out FILE.csv] [--formatted]
  mdx_query.py query   --app Vision --mdx-file q.mdx

Only SELECT / WITH ... SELECT statements are sent. Connection: --conn NAME (or dev/test/prod) from the connection manager (hyperion-connections), else its default. Optional:
XMLA_DATASOURCE, HYPERION_API_PY (default: api/python next to the skills folder, see hyperion_conn.find_api).
The last line printed is always:  RESULT {json}
Exit codes: 0 ok, 2 setup problem / statement refused, 3 unknown member/dimension/cube, 4 server/network error.
"""
import argparse
import csv
import datetime
import json
import os
import re
import sys

_SKILLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))   # <_wrk>/skills
sys.path.insert(0, os.path.join(_SKILLS, "hyperion-connections", "scripts"))
import hyperion_conn                                                      # stored connections (URL, user, encrypted password)
API = hyperion_conn.API                                                   # API clients: HYPERION_API_PY, the _wrk layout or install.json
CONN_ARG = hyperion_conn.take_conn_arg(sys.argv)                           # --conn NAME|dev|test|prod, any position
SOURCE = None
FORBIDDEN = re.compile(r"\b(ALTER|EXECUTE|CALCULATION|UPDATE|INSERT|DELETE|DROP|CREATE|EXPORT|IMPORT)\b", re.I)


def result(code, **kw):
    if SOURCE:
        kw = {"source": SOURCE, **kw}                                 # every answer names where the data came from
    kw["ok"] = code == 0
    print("RESULT " + json.dumps(kw, ensure_ascii=False))
    sys.exit(code)


def strip_strings(stmt):
    """Remove quoted names ([...], "...", '...') so the keyword check doesn't trip over member names."""
    return re.sub(r"\[[^\]]*\]|\"[^\"]*\"|'[^']*'", "", stmt)


def main():
    global SOURCE
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("cubes"); s.add_argument("--app", required=True)
    s = sub.add_parser("dims"); s.add_argument("--app", required=True); s.add_argument("--cube", required=True)
    s = sub.add_parser("members"); s.add_argument("--app", required=True); s.add_argument("--cube", required=True)
    s.add_argument("--dim", required=True); s.add_argument("--parent", help="member name; omit for the top of the dimension")
    s = sub.add_parser("query"); s.add_argument("--app", required=True)
    g = s.add_mutually_exclusive_group(required=True); g.add_argument("--mdx"); g.add_argument("--mdx-file")
    s.add_argument("--out", help="CSV file (default ./hyperion_data/mdx_<timestamp>.csv)")
    s.add_argument("--formatted", action="store_true", help="formatted values (as shown to users) instead of raw numbers")
    try:
        a = ap.parse_args()
    except SystemExit as e:
        if e.code:
            result(2, error="bad arguments (see usage above)")
        raise
    try:
        _, _, SOURCE = hyperion_conn.use(CONN_ARG, need="data")
    except hyperion_conn.ConnError as e:
        result(e.code, error=str(e), **e.extra)
    sys.path.insert(0, API)
    try:
        from hyperion_xmla import Xmla, XmlaError
    except ImportError as e:
        result(2, error=f"Hyperion client not found in {API} ({e}); set HYPERION_API_PY")

    stmt = None
    if a.cmd == "query":
        try:
            stmt = a.mdx if a.mdx is not None else open(a.mdx_file, encoding="utf-8").read()
        except OSError as e:
            result(2, error=f"cannot read --mdx-file: {e}")
        head = stmt.lstrip().upper()
        if not head.startswith(("SELECT", "WITH")) or FORBIDDEN.search(strip_strings(stmt)):
            result(2, error="only read-only MDX is allowed: SELECT ... or WITH ... SELECT ... (no ALTER, EXECUTE, CALCULATION ...)")

    cube = lambda c: c if "." in c else f"{a.app}.{c}"
    bracket = lambda n: n if n.startswith("[") else f"[{n}]"
    try:
        x = Xmla()
        if a.cmd == "cubes":
            names = [r.get("CUBE_NAME", "").split(".", 1)[-1] for r in x.cubes(a.app)]
            if not names:
                result(3, error=f"application {a.app!r} has no cubes or does not exist (names are exact)")
            result(0, app=a.app, cubes=names, mdx_from=[f"[{a.app}].[{n}]" for n in names])
        if a.cmd == "dims":
            d = x.dimensions(a.app, cube(a.cube))
            if not d:
                result(3, error=f"cube {a.cube!r} not found in {a.app!r}; run 'cubes'")
            result(0, app=a.app, cube=a.cube, dimensions=[r.get("DIMENSION_NAME") for r in d])
        if a.cmd == "members":
            allm = x.members(a.app, cube(a.cube), bracket(a.dim))
            if not allm:
                result(3, error=f"dimension {a.dim!r} not found in {a.cube!r}; run 'dims'")
            kids = {}
            for r in allm:
                if r.get("PARENT_UNIQUE_NAME") != r.get("MEMBER_UNIQUE_NAME"):
                    kids.setdefault(r.get("PARENT_UNIQUE_NAME"), []).append(r)
            root = next((r for r in allm if r.get("LEVEL_NUMBER") == "0"), allm[0])
            if a.parent:
                want = a.parent.strip("[]").lower()
                hit = [r for r in allm if want in ((r.get("MEMBER_NAME") or "").lower(), (r.get("MEMBER_ALIAS") or "").lower())]
                if not hit:
                    close = [r.get("MEMBER_NAME") for r in allm if want in ((r.get("MEMBER_NAME") or "") + " " + (r.get("MEMBER_ALIAS") or "")).lower()]
                    result(3, error=f"member {a.parent!r} not found in {a.dim}", did_you_mean=close[:10])
                root = hit[0]
            rows = kids.get(root.get("MEMBER_UNIQUE_NAME"), [])
            out = [{"name": r.get("MEMBER_NAME"), "alias": r.get("MEMBER_ALIAS") or None, "mdx": r.get("MEMBER_UNIQUE_NAME"),
                    "has_children": r.get("MEMBER_UNIQUE_NAME") in kids} for r in rows]
            for m in out[:200]:
                print(("+ " if m["has_children"] else "  ") + str(m["name"]) + (f"  ({m['alias']})" if m["alias"] and m["alias"] != m["name"] else ""))
            result(0, app=a.app, cube=a.cube, dim=a.dim, parent=root.get("MEMBER_NAME"), count=len(out), members=out[:200],
                   truncated=len(out) > 200, note="'+' = has children; use the name (or the mdx value) in MDX, not the alias")

        res = x.mdx(stmt, a.app)
        rows = res["rows"]
        if a.formatted and res.get("formatted"):
            ncols = res["axis_sizes"][0] if len(res["axis_sizes"]) > 1 else 1
            for r in range(1, len(rows)):
                rows[r] = [rows[r][0]] + [res["formatted"].get((r - 1) * ncols + c, rows[r][c + 1]) for c in range(len(rows[r]) - 1)]
        path = a.out or os.path.join("hyperion_data", f"mdx_{datetime.datetime.now():%Y%m%d_%H%M%S}.csv")
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows(rows)
        values = [v for r in rows[1:] for v in r[1:]]
        filled = sum(1 for v in values if v not in ("", None))
        for r in rows[:6]:
            print(" | ".join("" if v is None else str(v) for v in r[:8]))
        note = None
        if len(rows) <= 1 or not any(r[1:] for r in rows[1:]):
            note = "no rows: NON EMPTY removed everything, so this slice has no data. Check the WHERE members (for example Scenario and Version)"
        elif values and not filled:
            note = ("every cell is empty: dimensions not named in the query use their top member, which often has no data. "
                    "Add a WHERE clause with Scenario, Version, Entity, Year (and other dimensions) members")
        result(0, csv=os.path.abspath(path), rows=max(len(rows) - 1, 0), columns=max(len(rows[0]) - 1, 0) if rows else 0,
               cells_with_values=filled, empty_cells=len(values) - filled,
               slicer=[m.get("UName") for t in res.get("slicer") or [] for m in t] or None,
               warnings=res.get("warnings") or None, note=note)
    except XmlaError as e:
        msg = str(e)
        unknown = re.search(r"Unknown Member\s+(\S+)", msg) or "1260046" in msg or "Cube not found" in msg or "1042003" in msg
        hint = "check names with 'dims' and 'members' (member names are case-sensitive, write them as [Name])" if unknown else None
        result(3 if unknown else 4, error=msg[:400], hint=hint)
    except (OSError, ValueError) as e:
        result(4, error=f"{type(e).__name__}: {e}")
    except Exception as e:                                  # transport errors of the client (e.g. XmlaTransportError) are Exceptions
        result(4, error=f"{type(e).__name__}: {str(e)[:300]}")


if __name__ == "__main__":
    main()
