"""Snapshot store (SQLite per connection and application).

Contract: docs/contracts.md section 2."""
import datetime
import json
import os
import re
import sqlite3

SCHEMA_VERSION = 3
CONNECT_TIMEOUT_S = 30
ISO = "%Y-%m-%dT%H:%M:%S"
KEEP_OK_BUILDS = 3

# data tables (all carry a `build` column) and their writable columns
TABLES = {
    "dims": ["cube", "dim", "type"],
    "members": ["cube", "dim", "name", "generation", "parent", "ord"],
    "vocab": ["cube", "dim", "member", "kind", "text", "norm"],
    "props": ["cube", "dim", "member", "json"],
    "smart_lists": ["list_id", "name"],
    "smart_list_entries": ["list_name", "value", "name", "label", "ord"],
    "subvars": ["cube", "name", "value"],
    "time_model": ["cube", "json"],
    "rules": ["rule_id", "name", "kind", "plan_type", "script_hash", "json"],
    "rule_forms": ["rule_name", "form", "rule_type", "run_on_save", "run_on_load", "hide_prompt", "use_mru", "rtp", "ord", "flags"],
    "forms": ["form", "folder", "cube", "read_only", "hidden", "composite", "description", "props"],
    "form_axes": ["form", "axis", "dim", "member", "selection", "ord"],
    "form_parts": ["form", "part_form", "ord"],
}
AXIS_ORDER = {"pov": 0, "page": 1, "row": 2, "column": 3}

SCHEMA = [
    "CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)",
    "CREATE TABLE IF NOT EXISTS builds(id INTEGER PRIMARY KEY AUTOINCREMENT, status TEXT, role TEXT, "
    "started TEXT, finished TEXT, state TEXT, signals TEXT, counts TEXT, warnings TEXT)",
]
for _t, _cols in TABLES.items():
    SCHEMA.append("CREATE TABLE IF NOT EXISTS %s(build INTEGER, %s)" % (_t, ", ".join(_cols)))
    SCHEMA.append("CREATE INDEX IF NOT EXISTS ix_%s_build ON %s(build)" % (_t, _t))

# created only on a database of the current schema version (an old file is replaced, and may hold duplicates)
INDEXES = [
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_members ON members(build, cube, dim, name, COALESCE(parent, ''))",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_vocab ON vocab(build, cube, dim, member, kind, norm)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_props ON props(build, cube, dim, member)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_dims ON dims(build, cube, dim)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_subvars ON subvars(build, cube, name)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_time_model ON time_model(build, cube)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_smart_lists ON smart_lists(build, list_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_rule_forms ON rule_forms(build, rule_name, form)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_forms ON forms(build, form)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_form_axes ON form_axes(build, form, axis, dim, ord)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_form_parts ON form_parts(build, form, part_form)",
    "CREATE INDEX IF NOT EXISTS ix_form_axes_member ON form_axes(build, dim, member)",
    "CREATE INDEX IF NOT EXISTS ix_vocab_norm ON vocab(build, norm)",
    "CREATE INDEX IF NOT EXISTS ix_vocab_member ON vocab(build, cube, dim, member)",
]


def _now():
    return datetime.datetime.now()


def _iso(dt):
    return dt.strftime(ISO)


def base_dir():
    """Snapshot folder: env override, else per-OS default."""
    env = os.environ.get("HYPERION_KNOWLEDGE_DIR")
    if env:
        return os.path.expanduser(env)
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(local, "Hyperion", "knowledge")
    import _paths  # noqa: F401
    import hyperion_conn
    return os.path.join(hyperion_conn.DIR, "knowledge")


def _safe(name):
    return re.sub(r"[^A-Za-z0-9._-]", "_", str(name))


def db_path(connection, app, base=None):
    """Path of the snapshot file for a connection and application."""
    return os.path.join(base or base_dir(), _safe(connection), _safe(app) + ".db")


def _journal_pragma(conn, mode):
    """Run PRAGMA journal_mode=<mode> and return the mode the database reports (lower case)."""
    row = conn.execute("PRAGMA journal_mode=%s" % mode).fetchone()
    return str(row[0]).lower() if row else ""


def _set_journal_mode(conn):
    """WAL when the file system allows it, else the classic DELETE journal. Returns the mode in use."""
    if _journal_pragma(conn, "WAL") == "wal":
        return "wal"
    return _journal_pragma(conn, "DELETE") or "delete"


def _chmod(path, mode):
    if os.name != "nt" and os.path.exists(path):
        os.chmod(path, mode)


def _loads(text, default):
    if text is None or text == "":
        return default
    return json.loads(text)


class Store(object):
    """One SQLite snapshot with a build lifecycle and active-build reads."""

    def __init__(self, conn, path):
        self.conn = conn
        self.path = path
        self._schema_ok = True

    @classmethod
    def open(cls, connection, app, base=None):
        """Create folder, file and tables if missing and return the Store."""
        path = db_path(connection, app, base)
        folder = os.path.dirname(path)
        os.makedirs(folder, exist_ok=True)
        _chmod(folder, 0o700)
        conn = sqlite3.connect(path, isolation_level=None, timeout=CONNECT_TIMEOUT_S)
        conn.row_factory = sqlite3.Row
        _set_journal_mode(conn)
        for stmt in SCHEMA:
            conn.execute(stmt)
        store = cls(conn, path)
        row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        if row is None or str(row[0]) == str(SCHEMA_VERSION):
            for stmt in INDEXES:
                conn.execute(stmt)
        if row is None:
            conn.executemany("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                             [("schema_version", str(SCHEMA_VERSION)), ("connection", str(connection)),
                              ("app", str(app))])
        else:
            store._schema_ok = str(row[0]) == str(SCHEMA_VERSION)
        for suffix in ("", "-wal", "-shm"):
            _chmod(path + suffix, 0o600)
        return store

    def close(self):
        """Close the database connection."""
        self.conn.close()

    def schema_ok(self):
        """False when the file was written with another schema version."""
        row = self.conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        return row is not None and str(row[0]) == str(SCHEMA_VERSION)

    # build lifecycle
    def begin_build(self, role):
        """Insert a running build and return its id."""
        cur = self.conn.execute(
            "INSERT INTO builds(status, role, started, state) VALUES ('running', ?, ?, ?)",
            (role, _iso(_now()), json.dumps({"stage": "dims", "cursor": {}})))
        for suffix in ("-wal", "-shm"):
            _chmod(self.path + suffix, 0o600)
        return cur.lastrowid

    def resume(self):
        """(build_id, state) of the newest running build, or None."""
        row = self.conn.execute(
            "SELECT id, state FROM builds WHERE status='running' ORDER BY id DESC LIMIT 1").fetchone()
        if row is None:
            return None
        return row["id"], _loads(row["state"], {})

    def commit_chunk(self, build_id, state, rows):
        """Insert rows and save the state in one transaction (all or nothing)."""
        rows = rows or {}
        for table, items in rows.items():
            if table not in TABLES:
                raise ValueError("unknown table: %s" % table)
            for item in items:
                bad = [k for k in item if k not in TABLES[table]]
                if bad:
                    raise ValueError("unknown column(s) for %s: %s" % (table, ", ".join(sorted(bad))))
        self.conn.execute("BEGIN")
        try:
            for table, items in rows.items():
                for item in items:
                    cols = list(item.keys())
                    sql = "INSERT OR IGNORE INTO %s(build%s) VALUES (?%s)" % (
                        table, "".join(", " + c for c in cols), ", ?" * len(cols))
                    self.conn.execute(sql, [build_id] + [item[c] for c in cols])
            self.conn.execute("UPDATE builds SET state=? WHERE id=?", (json.dumps(state), build_id))
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def finish_build(self, build_id, signals, counts, warnings):
        """Mark the build ok (active) and prune old builds."""
        self.conn.execute(
            "UPDATE builds SET status='ok', finished=?, signals=?, counts=?, warnings=? WHERE id=?",
            (_iso(_now()), json.dumps(signals), json.dumps(counts), json.dumps(warnings), build_id))
        self._prune()

    def _prune(self):
        keep = [r[0] for r in self.conn.execute(
            "SELECT id FROM builds WHERE status='ok' ORDER BY id DESC LIMIT ?", (KEEP_OK_BUILDS,))]
        marks = ",".join("?" * len(keep)) or "NULL"
        doomed = [r[0] for r in self.conn.execute(
            "SELECT id FROM builds WHERE status IN ('ok', 'failed') AND id NOT IN (%s)" % marks, keep)]
        if not doomed:
            return
        self.conn.execute("BEGIN")
        try:
            for table in TABLES:
                self.conn.execute("DELETE FROM %s WHERE build IN (%s)" % (table, ",".join("?" * len(doomed))),
                                  doomed)
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def fail_build(self, build_id, reason):
        """Mark the build failed and keep the reason in its warnings."""
        self.conn.execute("UPDATE builds SET status='failed', finished=?, warnings=? WHERE id=?",
                          (_iso(_now()), json.dumps({"reason": reason}), build_id))

    def active_build(self):
        """The newest ok build as a dict with decoded JSON fields, or None."""
        row = self.conn.execute("SELECT * FROM builds WHERE status='ok' ORDER BY id DESC LIMIT 1").fetchone()
        if row is None:
            return None
        out = dict(row)
        out["state"] = _loads(out["state"], {})
        out["signals"] = _loads(out["signals"], {})
        out["counts"] = _loads(out["counts"], {})
        out["warnings"] = _loads(out["warnings"], [])
        return out

    # reads (active build)
    def _active_id(self):
        if not self.schema_ok():
            return None
        row = self.conn.execute("SELECT id FROM builds WHERE status='ok' ORDER BY id DESC LIMIT 1").fetchone()
        return row[0] if row else None

    def _select(self, sql, params=()):
        bid = self._active_id()
        if bid is None:
            return []
        return [dict(r) for r in self.conn.execute(sql, (bid,) + tuple(params)).fetchall()]

    def cubes(self):
        """Cube names of the active build."""
        return [r["cube"] for r in self._select("SELECT DISTINCT cube FROM dims WHERE build=? ORDER BY cube")]

    def dims(self, cube):
        """[{dim, type}] of a cube."""
        return self._select("SELECT dim, type FROM dims WHERE build=? AND cube=? ORDER BY rowid", (cube,))

    def members(self, cube, dim):
        """[{name, generation, parent, ord}] in outline order."""
        return self._select("SELECT name, generation, parent, ord FROM members WHERE build=? AND cube=? "
                            "AND dim=? ORDER BY ord", (cube, dim))

    def vocab(self, norm=None, kind_prefix=None, cube=None, dim=None):
        """Vocabulary rows filtered by norm, kind prefix, cube and dim."""
        sql = "SELECT cube, dim, member, kind, text, norm FROM vocab WHERE build=?"
        params = []
        if norm is not None:
            sql += " AND norm=?"
            params.append(norm)
        if kind_prefix is not None:
            sql += " AND kind LIKE ? ESCAPE '\\'"
            esc = kind_prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            params.append(esc + "%")
        if cube is not None:
            sql += " AND cube=?"
            params.append(cube)
        if dim is not None:
            sql += " AND dim=?"
            params.append(dim)
        return self._select(sql + " ORDER BY rowid", params)

    def props(self, cube, dim, member):
        """Decoded member properties dict ({} when unknown)."""
        rows = self._select("SELECT json FROM props WHERE build=? AND cube=? AND dim=? AND member=?",
                            (cube, dim, member))
        return _loads(rows[0]["json"], {}) if rows else {}

    def smart_lists(self):
        """[{list_id, name, entries:[{value, name, label}]}]."""
        out = []
        for lst in self._select("SELECT list_id, name FROM smart_lists WHERE build=? ORDER BY rowid"):
            entries = self._select("SELECT value, name, label FROM smart_list_entries WHERE build=? "
                                   "AND list_name=? ORDER BY ord", (lst["name"],))
            out.append({"list_id": lst["list_id"], "name": lst["name"], "entries": entries})
        return out

    def subvars(self, cube):
        """{name: value} of a cube."""
        return dict((r["name"], r["value"]) for r in
                    self._select("SELECT name, value FROM subvars WHERE build=? AND cube=?", (cube,)))

    def time_model(self, cube):
        """Decoded time model dict of a cube ({} when unknown)."""
        rows = self._select("SELECT json FROM time_model WHERE build=? AND cube=?", (cube,))
        return _loads(rows[0]["json"], {}) if rows else {}

    def rules(self, kind=None):
        """Rule rows with the stored json fields merged in (row keys win)."""
        sql = "SELECT rule_id, name, kind, plan_type, script_hash, json FROM rules WHERE build=?"
        params = []
        if kind is not None:
            sql += " AND kind=?"
            params.append(kind)
        out = []
        for r in self._select(sql + " ORDER BY rowid", params):
            extra = _loads(r.pop("json"), {})
            merged = dict(extra)
            merged.update(r)
            out.append(merged)
        return out

    def rule_forms(self, rule_name):
        """Form names used by a rule, ordered."""
        return [r["form"] for r in self._select(
            "SELECT form FROM rule_forms WHERE build=? AND rule_name=? ORDER BY form", (rule_name,))]

    # forms (ADR-001: form definitions are the first evidence of where data is shown and entered)
    def forms(self):
        """[{form, folder, cube, read_only, hidden, composite, description}] ordered by name; read_only/hidden None = unknown."""
        return self._select("SELECT form, folder, cube, read_only, hidden, composite, description FROM forms "
                            "WHERE build=? ORDER BY form")

    def form(self, name):
        """The forms() row of one form (exact name), or None."""
        rows = self._select("SELECT form, folder, cube, read_only, hidden, composite, description FROM forms "
                            "WHERE build=? AND form=?", (name,))
        return rows[0] if rows else None

    def form_axes(self, name):
        """[{axis, dim, member, selection, ord}] of a form: pov, page, row, column in that order, then dimension, outline order.

        member is the plain member name (None for a function such as IDescendants(...)); selection is the raw text."""
        rows = self._select("SELECT axis, dim, member, selection, ord FROM form_axes WHERE build=? AND form=? ORDER BY rowid",
                            (name,))
        return sorted(rows, key=lambda r: AXIS_ORDER.get(r["axis"], 9))

    def form_parts(self, name):
        """Names of the parts of a composite form, in order ([] for a simple form)."""
        return [r["part_form"] for r in self._select(
            "SELECT part_form FROM form_parts WHERE build=? AND form=? ORDER BY ord", (name,))]

    def forms_with_member(self, dim, member):
        """[{form, axis, dim, member, selection}] of forms whose axes hold `member` (equality on the member column) in `dim`
        (dim None = any dimension)."""
        sql = "SELECT form, axis, dim, member, selection FROM form_axes WHERE build=? AND member=?"
        params = [member]
        if dim is not None:
            sql += " AND dim=?"
            params.append(dim)
        rows = self._select(sql + " ORDER BY form, rowid", params)
        return sorted(rows, key=lambda r: (r["form"], AXIS_ORDER.get(r["axis"], 9)))

    def rule_forms_full(self, rule_name=None, form=None):
        """[{rule_name, form, rule_type, run_on_save, run_on_load, hide_prompt, use_mru, rtp, ord, flags}] with the attach flags
        (1/0, None = not sent; flags = decoded dict of all attributes the server sent), optionally for one rule and/or form."""
        sql = ("SELECT rule_name, form, rule_type, run_on_save, run_on_load, hide_prompt, use_mru, rtp, ord, flags "
               "FROM rule_forms WHERE build=?")
        params = []
        if rule_name is not None:
            sql += " AND rule_name=?"
            params.append(rule_name)
        if form is not None:
            sql += " AND form=?"
            params.append(form)
        rows = self._select(sql + " ORDER BY form, ord, rule_name", params)
        for r in rows:
            r["flags"] = _loads(r["flags"], {})
        return rows


def _parse_time(text):
    """Parse 'YYYYMMDDHHMMSS' or ISO text into a datetime (None when unparseable)."""
    text = str(text).strip()
    for fmt in ("%Y%m%d%H%M%S", ISO, "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _stamps_differ(build_signals, signals):
    for field in ("outline_stamp", "schema_stamp"):
        live = signals.get(field) or {}
        saved = build_signals.get(field) or {}
        for cube, stamp in live.items():
            if stamp is not None and cube in saved and saved[cube] != stamp:
                return True
    return False


def _refreshed_after(build, signals):
    job = signals.get("last_refresh_job")
    if not job:
        return False
    when = _parse_time(job)
    done = _parse_time(build.get("finished") or "")
    return when is not None and done is not None and when > done


def staleness(build, signals, now=None, max_age_days=7):
    """Reasons the snapshot is out of date: outline, rules, age (or no_build)."""
    if not build:
        return ["no_build"]
    signals = signals or {}
    saved = build.get("signals") or {}
    reasons = []
    if _stamps_differ(saved, signals) or _refreshed_after(build, signals):
        reasons.append("outline")
    live_hash = signals.get("rule_hash")
    if live_hash is not None and live_hash != saved.get("rule_hash"):
        reasons.append("rules")
    done = _parse_time(build.get("finished") or "")
    if done is not None and ((now or _now()) - done) > datetime.timedelta(days=max_age_days):
        reasons.append("age")
    return reasons
