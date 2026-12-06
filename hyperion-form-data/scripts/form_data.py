#!/usr/bin/env python3
"""Read DATA of Hyperion Planning forms through the Smart View protocol, read-only, and save it as CSV.

  form_data.py forms  --app Vision [--match TEXT]                       # list forms (name, kind, plan type, folder)
  form_data.py layout --app Vision --form "Balance Sheet - Forecast"    # which dimension is on POV / rows / columns / page
  form_data.py get    --app Vision --form "Balance Sheet - Forecast" [--page Entity=TD ...] [--suppress-missing] [--out DIR]

Connection: --conn NAME (or dev/test/prod) from the connection manager (hyperion-connections), else its default. Optional: HYPERION_API_PY (default: api/python next to the skills folder, see hyperion_conn.find_api).
The client refuses every write/execute request (SaveGrid, LaunchBusinessRule, ...) - nothing here can change data.
The last line printed is always:  RESULT {json}
Exit codes: 0 ok, 2 setup problem, 3 form/member not found, 4 server/network error.
"""
import argparse
import csv
import difflib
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


def result(code, **kw):
    if SOURCE:
        kw = {"source": SOURCE, **kw}                                 # every answer names where the data came from
    kw["ok"] = code == 0
    print("RESULT " + json.dumps(kw, ensure_ascii=False))
    sys.exit(code)


def safe(name):
    return re.sub(r"[^A-Za-z0-9._ -]+", "_", name).strip() or "_"


def label_map(sv, form):
    """{member name: label} for the form's row/column members, e.g. '1110' -> '1110: Cash', '420' -> '420 (Sales East)'.
    The two GetFormMembers answers (alias table None / Default) list the same members in the same order. {} if unavailable."""
    try:
        named = {d["name"]: d["members"] for d in sv.form_layout(form, alias="None")["dims"]}
        alias = {d["name"]: d["members"] for d in sv.form_layout(form)["dims"]}
    except Exception:                                                 # labels are a convenience; never fail the read
        return {}
    out = {}
    for dim, names in named.items():
        als = alias.get(dim, [])
        if len(als) != len(names):
            continue
        for n, al in zip(names, als):
            if n.startswith("x--") or not al or al == n or al.startswith("x--"):
                continue
            out[n] = al if al.startswith(n) else f"{n} ({al})"
    return out


def write_slice(sl, path, labels=None):
    """CSV of the grid. Header rows (one per column dimension) and label columns (one per row dimension) show
    member name + alias when labels are known, e.g. '1110: Cash'; data cells are unchanged."""
    grid = sl["grid"]
    if labels:
        nhead = sum(1 for d in sl["dims"] if d.get("col") is not None) or 1
        nlab = sum(1 for d in sl["dims"] if d.get("row") is not None) or 1
        grid = [[labels.get(v, v) if (r < nhead or c < nlab) else v for c, v in enumerate(row)] for r, row in enumerate(grid)]
    with open(path, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(grid)
    pov = {d["name"]: d.get("pov") for d in sl["dims"] if d.get("pov")}
    filled = sum(1 for r in sl["grid"][1:] for v in r[1:] if v not in ("", None))
    return {"csv": os.path.abspath(path), "rows": sl["rows"], "cols": sl["cols"], "pov": pov, "cells_with_values": filled}


def page_choices(sv, form):
    """{page dimension: [(member name, alias), ...]} - the server only accepts member NAMES as page values."""
    named = {d["name"]: d["members"] for d in sv.form_layout(form, alias="None")["dims"] if d.get("page") is not None}
    alias = {d["name"]: d["members"] for d in sv.form_layout(form)["dims"] if d.get("page") is not None}
    return {k: [(n, alias.get(k, v)[i] if i < len(alias.get(k, v)) else n) for i, n in enumerate(v) if not n.startswith("x--")]
            for k, v in named.items()}


def main():
    global SOURCE
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("forms"); s.add_argument("--app", required=True); s.add_argument("--match", help="case-insensitive text in the form name")
    s = sub.add_parser("layout"); s.add_argument("--app", required=True); s.add_argument("--form", required=True)
    s = sub.add_parser("get"); s.add_argument("--app", required=True); s.add_argument("--form", required=True)
    s.add_argument("--page", action="append", default=[], metavar="DIM=MEMBER", help="choose a page member (repeatable)")
    s.add_argument("--suppress-missing", action="store_true", help="drop rows/columns without data")
    s.add_argument("--out", default="hyperion_data", help="output folder (default ./hyperion_data)")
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
    pages = {}
    for p in getattr(a, "page", []):
        if "=" not in p:
            result(2, error=f"--page needs DIM=MEMBER, got {p!r}")
        k, v = p.split("=", 1)
        pages[k.strip()] = v.strip()
    sys.path.insert(0, API)
    try:
        from hyperion_sv import SmartView, SmartViewError
    except ImportError as e:
        result(2, error=f"Hyperion client not found in {API} ({e}); set HYPERION_API_PY")

    try:
        with SmartView() as sv:
            apps = sv.applications()
            if a.app not in apps:
                result(3, error=f"application {a.app!r} not found", applications=apps)
            sv.open_application(a.app)
            sv.open_cube(sv.cubes()[0])
            catalog = {f["name"]: dict(f, folder=folder) for folder, f in sv.walk_forms("/")}

            if a.cmd == "forms":
                rows = [f for f in catalog.values() if not a.match or a.match.lower() in f["name"].lower()]
                for f in rows:
                    print(f"{f['kind']:15} {f['plan_type'] or '-':6} {f['folder']}/{f['name']}")
                result(0 if rows else 3, app=a.app, count=len(rows),
                       forms=[{"name": f["name"], "kind": f["kind"], "plan_type": f["plan_type"], "folder": f["folder"]} for f in rows][:200],
                       error=None if rows else ("no form name contains that text" if a.match else
                                                "this application has no data forms; read its data with MDX (hyperion-mdx-query skill)"))

            meta = catalog.get(a.form)
            if meta is None:
                close = difflib.get_close_matches(a.form, list(catalog), n=5, cutoff=0.4)
                close += [n for n in catalog if a.form.lower() in n.lower() and n not in close][:5]
                result(3, app=a.app, error=f"form {a.form!r} not found (names are exact)", did_you_mean=close[:8])
            composite = meta["type"] == "16" or not meta["plan_type"]
            if meta["plan_type"]:
                sv.open_cube(meta["plan_type"])

            if a.cmd == "layout":
                if composite:
                    result(0, app=a.app, form=a.form, kind="composite form",
                           note="a composite form has no layout of its own; 'get' returns one CSV per subform")
                lay = sv.form_layout(a.form)
                axes = {"pov": {}, "page": {}, "rows": [], "columns": []}
                choices = page_choices(sv, a.form)
                for d in lay["dims"]:
                    if d.get("row") is not None:
                        axes["rows"].append(d["name"])
                    elif d.get("col") is not None:
                        axes["columns"].append(d["name"])
                    elif d.get("page") is not None:
                        axes["page"][d["name"]] = [f"{n} ({al})" if al != n else n for n, al in choices.get(d["name"], [])][:60]
                    else:
                        axes["pov"][d["name"]] = d.get("pov")
                result(0, app=a.app, form=a.form, cube=lay["cube"], **axes,
                       note="page values: give --page DIM=NAME (the part before the brackets); the alias also works" if axes["page"] else None)

            if pages and not composite:
                choices = page_choices(sv, a.form)
                for dim in list(pages):
                    if dim not in choices:
                        result(3, app=a.app, error=f"{dim!r} is not a page dimension of this form", page_dimensions=list(choices))
                    want = pages[dim]
                    match = [n for n, al in choices[dim] if want == n] or [n for n, al in choices[dim] if want.lower() in (n.lower(), al.lower())]
                    if not match:
                        result(3, app=a.app, error=f"{want!r} is not a page member of {dim} on this form",
                               choices=[f"{n} ({al})" if al != n else n for n, al in choices[dim]][:60])
                    pages[dim] = match[0]

            out = os.path.join(a.out, safe(a.app))
            os.makedirs(out, exist_ok=True)
            files = []
            if composite:
                if pages:
                    result(2, error="--page is not supported for composite forms; get a subform by its own name instead")
                for i, sl in enumerate(sv.composite_form(a.form), 1):
                    files.append(dict(write_slice(sl, os.path.join(out, f"{safe(a.form)}__{i}_{safe(os.path.basename(sl['form']))}.csv"), label_map(sv, os.path.basename(sl["form"]))),
                                      subform=sl["form"]))
            else:
                if pages or a.suppress_missing:
                    sl = sv.form_data_at(a.form, pages=pages or None, suppress_missing_rows=a.suppress_missing,
                                         suppress_missing_cols=a.suppress_missing)
                else:
                    sl = sv.form_data(a.form)
                shown = {d["name"]: d.get("display", "") for d in sl["dims"]}
                wrong = {k: shown.get(k) for k, v in pages.items() if not str(shown.get(k, "")).split(":")[0] == v}
                if wrong:
                    result(4, app=a.app, error="the server ignored the page selection", requested=pages, shown=wrong)
                suffix = "".join(f"__{safe(v)}" for v in pages.values())
                files.append(dict(write_slice(sl, os.path.join(out, safe(a.form) + suffix + ".csv"), label_map(sv, a.form)),
                                  page={k: shown.get(k) for k in shown if k in pages} or None))
            result(0, app=a.app, form=a.form, kind="composite form" if composite else "form", pages=pages or None, files=files)
    except SmartViewError as e:
        desc = getattr(e, "desc", str(e))
        code = 3 if str(getattr(e, "code", "")) in ("4996", "4997", "60000") else 4
        hint = {"20001": "wrong password or user of the connection (check it with the hyperion-connections skill)",
                "4996": "a member name does not exist for this plan type; check spelling with 'layout'",
                "4997": "a dimension name is wrong; check with 'layout'"}.get(str(getattr(e, "code", "")))
        result(code, app=a.app, error=f"error {getattr(e, 'code', '?')}: {str(desc)[:300]}", hint=hint)
    except OSError as e:
        result(4, error=f"{type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
