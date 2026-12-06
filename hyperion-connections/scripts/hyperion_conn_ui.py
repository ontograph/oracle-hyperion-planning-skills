"""Full-screen connection manager (curses) for hyperion_conn.py: create, view, edit, set password, test, explore, delete.
Run it in your own terminal:  python3 ~/.claude/skills/hyperion-connections/scripts/hyperion_conn.py ui
Passwords are typed without echo and stored encrypted; they are never shown again."""
import curses
import json

import hyperion_conn as H

KEYS = " ↑↓ move  Enter view  a add  e edit  p password  s default  t test  x explore  d delete  q quit "
FORM = [("name", "Name", None), ("env", "Environment", H.ENVS), ("role", "Role", H.ROLES), ("release", "Release", H.RELEASES),
        ("url", "Gate URL", None), ("user", "User", None), ("description", "Description", None),
        ("password", "Password", "secret"),
        ("sv_url", "Smart View URL (optional)", None), ("xmla_url", "XMLA URL (optional)", None),
        ("planning_url", "Planning URL (optional)", None), ("lcm_url", "LCM URL (optional)", None),
        ("essbase_rest_url", "Essbase REST URL (optional)", None), ("sv_server", "Smart View server (optional)", None),
        ("xmla_datasource", "XMLA data source (optional)", None)]


def _put(win, y, x, text, attr=0):
    h, w = win.getmaxyx()
    if 0 <= y < h and x < w - 1:
        try:
            win.addnstr(y, x, text, w - 1 - x, attr)
        except curses.error:
            pass


def edit_line(win, y, x, width, initial="", secret=False):
    """Tiny line editor. Enter = accept, Esc = cancel (None). Secret: shows '*' per character."""
    buf = list(initial)
    curses.curs_set(1)
    try:
        while True:
            shown = ("*" * len(buf)) if secret else "".join(buf)
            _put(win, y, x, " " * width)
            _put(win, y, x, shown[-(width - 1):], curses.A_UNDERLINE)
            win.move(y, min(x + len(shown), x + width - 1))
            ch = win.get_wch()
            if ch in ("\n", "\r", curses.KEY_ENTER):
                return "".join(buf)
            if ch == "\x1b":
                return None
            if ch in (curses.KEY_BACKSPACE, "\x7f", "\b"):
                if buf:
                    buf.pop()
            elif ch == "\x15":                                   # Ctrl-U clears
                buf = []
            elif isinstance(ch, str) and ch.isprintable():
                buf.append(ch)
    finally:
        curses.curs_set(0)


def pager(scr, title, lines):
    top = 0
    while True:
        scr.erase()
        h, w = scr.getmaxyx()
        _put(scr, 0, 0, f" {title} ".ljust(w), curses.A_REVERSE)
        for i, line in enumerate(lines[top:top + h - 2]):
            _put(scr, 1 + i, 1, line)
        _put(scr, h - 1, 0, " ↑↓ PgUp PgDn scroll   q / Esc back ".ljust(w), curses.A_REVERSE)
        ch = scr.getch()
        if ch in (ord("q"), 27):
            return
        if ch == curses.KEY_DOWN:
            top = min(top + 1, max(0, len(lines) - (h - 2)))
        elif ch == curses.KEY_UP:
            top = max(0, top - 1)
        elif ch == curses.KEY_NPAGE:
            top = min(top + h - 2, max(0, len(lines) - (h - 2)))
        elif ch == curses.KEY_PPAGE:
            top = max(0, top - (h - 2))


def ask(scr, question):
    h, w = scr.getmaxyx()
    _put(scr, h - 2, 0, (" " + question + " [y/N] ").ljust(w), curses.A_BOLD)
    return scr.getch() in (ord("y"), ord("Y"))


def form(scr, title, values):
    """Edit a connection. Returns (values, password or None) or None when cancelled."""
    vals = {k: values.get(k) or "" for k, _, _ in FORM}
    for k, _, choices in FORM:
        if isinstance(choices, tuple) and not vals[k]:
            vals[k] = choices[0] if k != "release" else "11.1.2.4"
    password, row, msg = None, 0, ""
    items = FORM + [("_save", "[ Save ]", None), ("_cancel", "[ Cancel ]", None)]
    while True:
        scr.erase()
        h, w = scr.getmaxyx()
        _put(scr, 0, 0, f" {title} ".ljust(w), curses.A_REVERSE)
        for i, (k, lab, choices) in enumerate(items):
            attr = curses.A_REVERSE if i == row else 0
            if k.startswith("_"):
                _put(scr, 2 + i, 2, lab, attr | curses.A_BOLD)
                continue
            if choices == "secret":
                shown = "(new password typed)" if password else ("stored - Enter to change" if values.get("_has_pw") else "(not set)")
            elif isinstance(choices, tuple):
                shown = "◀ " + vals[k] + " ▶"
            else:
                shown = vals[k]
            _put(scr, 2 + i, 2, f"{lab:30}", attr)
            _put(scr, 2 + i, 33, shown)
        _put(scr, h - 2, 0, (" " + msg).ljust(w), curses.A_BOLD)
        _put(scr, h - 1, 0, " ↑↓ field  Enter edit/choose  ◀ ▶ change choice  Esc cancel ".ljust(w), curses.A_REVERSE)
        ch = scr.getch()
        k, lab, choices = items[row]
        if ch == 27:
            return None
        if ch == curses.KEY_UP:
            row = (row - 1) % len(items)
        elif ch in (curses.KEY_DOWN, 9):
            row = (row + 1) % len(items)
        elif ch in (curses.KEY_LEFT, curses.KEY_RIGHT) and isinstance(choices, tuple):
            i = choices.index(vals[k]) if vals[k] in choices else 0
            vals[k] = choices[(i + (1 if ch == curses.KEY_RIGHT else -1)) % len(choices)]
        elif ch in (10, 13, curses.KEY_ENTER):
            if k == "_cancel":
                return None
            if k == "_save":
                try:
                    if not values.get("_has_pw") and not password:
                        msg = "set a password first (Password field)"
                        continue
                    return {kk: (vv or None) for kk, vv in vals.items()}, password
                except H.ConnError as e:
                    msg = str(e)
                    continue
            if isinstance(choices, tuple):
                i = choices.index(vals[k]) if vals[k] in choices else 0
                vals[k] = choices[(i + 1) % len(choices)]
            elif choices == "secret":
                p1 = edit_line(scr, 2 + row, 33, max(10, w - 35), secret=True)
                if p1:
                    _put(scr, h - 2, 0, " type it again:".ljust(w), curses.A_BOLD)
                    p2 = edit_line(scr, h - 2, 17, max(10, w - 19), secret=True)
                    if p1 == p2:
                        password, msg = p1, "password accepted (saved encrypted on Save)"
                    else:
                        msg = "the two entries differ - password not changed"
            else:
                new = edit_line(scr, 2 + row, 33, max(10, w - 35), vals[k])
                if new is not None:
                    vals[k] = new.strip()


def run_ui():
    curses.wrapper(_main)


def _main(scr):
    curses.curs_set(0)
    scr.keypad(True)
    row, msg = 0, ""
    while True:
        try:
            store = H.load()
        except H.ConnError as e:
            pager(scr, "Cannot open the connection store", [str(e)])
            return
        names = sorted(store["connections"], key=lambda n: (H.ENVS.index(store["connections"][n]["env"]), n))
        row = max(0, min(row, len(names) - 1))
        scr.erase()
        h, w = scr.getmaxyx()
        mode = store.get("vault", {}).get("mode", "not created yet")
        _put(scr, 0, 0, f" Hyperion connections - {H.STORE}  (vault: {mode}) ".ljust(w), curses.A_REVERSE)
        _put(scr, 2, 1, f"  {'NAME':20} {'ENV':5} {'ROLE':9} {'RELEASE':9} {'URL':32} {'USER':12} PASSWORD", curses.A_BOLD)
        for i, n in enumerate(names):
            c = store["connections"][n]
            line = (f"{'*' if store.get('default') == n else ' '} {n:20} {c['env']:5} {c['role']:9} {c.get('release', ''):9} "
                    f"{c['url']:32} {c['user']:12} {'stored' if c.get('password') else 'MISSING'}")
            _put(scr, 3 + i, 1, line, curses.A_REVERSE if i == row else 0)
        if not names:
            _put(scr, 4, 3, "No connections yet - press  a  to add one.")
        _put(scr, h - 2, 0, (" " + msg).ljust(w), curses.A_BOLD)
        _put(scr, h - 1, 0, KEYS.ljust(w), curses.A_REVERSE)
        ch = scr.getch()
        msg = ""
        cur = names[row] if names else None
        try:
            if ch in (ord("q"), 27):
                return
            if ch == curses.KEY_UP:
                row -= 1
            elif ch == curses.KEY_DOWN:
                row += 1
            elif ch == ord("a"):
                got = form(scr, "New connection", {"url": "https://EPM-HOST:19000"})
                if got:
                    vals, pw = got
                    H.upsert(store, vals["name"] or "", vals)
                    if pw:
                        H.set_password(store, vals["name"], pw)
                    store["default"] = store.get("default") or vals["name"]
                    H.save(store)
                    msg = f"saved {vals['name']}"
            elif cur and ch == ord("e"):
                c = store["connections"][cur]
                got = form(scr, f"Edit {cur}", dict(c, name=cur, _has_pw=bool(c.get("password"))))
                if got:
                    vals, pw = got
                    H.upsert(store, vals["name"] or cur, vals, old_name=cur)
                    if pw:
                        H.set_password(store, vals["name"] or cur, pw)
                    H.save(store)
                    msg = f"saved {vals['name'] or cur}"
            elif cur and ch == ord("p"):
                _put(scr, h - 2, 0, f" new password for {cur}:".ljust(w), curses.A_BOLD)
                p1 = edit_line(scr, h - 2, len(cur) + 20, max(10, w - len(cur) - 22), secret=True)
                if p1:
                    _put(scr, h - 2, 0, " again:".ljust(w), curses.A_BOLD)
                    p2 = edit_line(scr, h - 2, 9, max(10, w - 11), secret=True)
                    if p1 == p2:
                        H.set_password(store, cur, p1)
                        H.save(store)
                        msg = f"password of {cur} stored (encrypted)"
                    else:
                        msg = "the two entries differ - nothing stored"
            elif cur and ch == ord("s"):
                store["default"] = cur
                H.save(store)
                msg = f"default connection: {cur}"
            elif cur and ch == ord("d"):
                if ask(scr, f"Delete connection {cur} and its stored password?"):
                    del store["connections"][cur]
                    if store.get("default") == cur:
                        store["default"] = None
                    H.save(store)
                    msg = f"deleted {cur}"
            elif cur and ch in (10, 13, curses.KEY_ENTER, ord("v")):
                d = H.public(cur, store["connections"][cur], store)
                pager(scr, f"{cur} - {H.label(cur, store['connections'][cur])}", json.dumps(d, indent=2).splitlines())
            elif cur and ch == ord("t"):
                _put(scr, h - 2, 0, f" testing {cur} (read-only logins) ...".ljust(w), curses.A_BOLD)
                scr.refresh()
                n, src, checks = H.test(cur)
                lines = [f"{'OK  ' if c['ok'] else 'FAIL'}  {c['service']:24} {c['detail']}" for c in checks]
                pager(scr, f"Test of {src}", lines)
            elif cur and ch == ord("x"):
                _put(scr, h - 2, 0, f" exploring {cur} ...".ljust(w), curses.A_BOLD)
                scr.refresh()
                n, src, tree = H.explore(cur)
                lines = []
                for t in tree:
                    lines += [f"{t['application']}", f"   plan types:    {', '.join(t['plan_types'])}",
                              f"   Essbase cubes: {', '.join(t['essbase_cubes'])}",
                              f"   forms ({t['forms']}): {', '.join(t['first_forms'])}{' ...' if t['forms'] > 10 else ''}", ""]
                pager(scr, f"Explore {src}", lines)
        except H.ConnError as e:
            msg = str(e)
        except Exception as e:                                    # keep the manager open on any server error
            msg = f"{type(e).__name__}: {str(e)[:150]}"
