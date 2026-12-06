"""Hyperion connection manager - desktop window (tkinter). Windows, macOS and Linux (X display).

    Windows:  py hyperion_conn.py gui          (or double-click "Hyperion Connections.pyw")
    macOS:    python3 hyperion_conn.py gui     (python.org Python includes Tk; Homebrew: brew install python-tk)
    Linux:    python3.13 hyperion_conn.py gui  (needs a display, e.g. ssh -X)

Same store, same encryption and same rules as the command line (hyperion_conn.py): passwords are typed here, stored
encrypted, and never shown again. Test and Explore run read-only calls in a background thread."""
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

import hyperion_conn as H

ENV_COLORS = {"dev": "#2e7d32", "test": "#b26a00", "prod": "#c62828"}
TEXT_FIELDS = [("url", "Gate URL"), ("user", "User"), ("description", "Description")]
ADVANCED = [("sv_url", "Smart View URL"), ("xmla_url", "XMLA URL"), ("planning_url", "Planning URL"), ("lcm_url", "LCM URL"),
            ("essbase_rest_url", "Essbase REST URL"), ("sv_server", "Smart View server"), ("xmla_datasource", "XMLA data source")]
COLUMNS = (("name", "Name", 150), ("env", "Env", 50), ("role", "Role", 80), ("release", "Release", 70),
           ("url", "URL", 210), ("user", "User", 90), ("password", "Password", 75), ("default", "Default", 55))


class App:
    def __init__(self, root):
        self.root, self.current, self.jobs = root, None, queue.Queue()
        root.title("Hyperion connections")
        root.minsize(980, 620)
        self.v = {k: tk.StringVar() for k in ("name", "env", "role", "release", "filter") + tuple(k for k, _ in TEXT_FIELDS + ADVANCED)}
        self.pw1, self.pw2 = tk.StringVar(), tk.StringVar()
        self.status = tk.StringVar()
        self._build()
        self.refresh()
        self.new()
        root.after(150, self._poll)

    # ------------------------------------------------------------------ layout
    def _build(self):
        r = self.root
        top = ttk.Frame(r, padding=(8, 6)); top.pack(fill="x")
        ttk.Label(top, text="Store: " + H.STORE, foreground="#555").pack(side="left")
        ttk.Label(top, text="Environment").pack(side="right", padx=(0, 4))
        f = ttk.Combobox(top, textvariable=self.v["filter"], values=("all",) + H.ENVS, width=6, state="readonly")
        f.pack(side="right", padx=4); f.set("all"); f.bind("<<ComboboxSelected>>", lambda e: self.refresh())

        body = ttk.PanedWindow(r, orient="horizontal"); body.pack(fill="both", expand=True, padx=8)
        left = ttk.Frame(body); body.add(left, weight=3)
        self.tree = ttk.Treeview(left, columns=[c for c, _, _ in COLUMNS], show="headings", selectmode="browse")
        for c, label, w in COLUMNS:
            self.tree.heading(c, text=label); self.tree.column(c, width=w, anchor="w")
        for env, col in ENV_COLORS.items():
            self.tree.tag_configure(env, foreground=col)
        sb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview); self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True); sb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.load_selected())

        right = ttk.Frame(body, padding=(10, 0)); body.add(right, weight=2)
        form = ttk.LabelFrame(right, text="Connection", padding=8); form.pack(fill="x")
        row = 0

        def line(label, widget):
            nonlocal row
            ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", pady=2)
            widget.grid(row=row, column=1, sticky="ew", pady=2)
            row += 1
        form.columnconfigure(1, weight=1)
        line("Name", ttk.Entry(form, textvariable=self.v["name"]))
        line("Environment", ttk.Combobox(form, textvariable=self.v["env"], values=H.ENVS, state="readonly"))
        line("Role", ttk.Combobox(form, textvariable=self.v["role"], values=H.ROLES, state="readonly"))
        line("Release", ttk.Combobox(form, textvariable=self.v["release"], values=H.RELEASES, state="readonly"))
        for k, label in TEXT_FIELDS:
            line(label, ttk.Entry(form, textvariable=self.v[k]))
        self.pw_state = ttk.Label(form, foreground="#555")
        line("Password", self.pw_state)
        line("New password", ttk.Entry(form, textvariable=self.pw1, show="•"))
        line("Repeat", ttk.Entry(form, textvariable=self.pw2, show="•"))

        self.adv_open = tk.BooleanVar(value=False)
        ttk.Checkbutton(right, text="Advanced: per-service URLs (optional)", variable=self.adv_open,
                        command=self._toggle_adv).pack(anchor="w", pady=(6, 0))
        self.adv = ttk.Frame(right, padding=(8, 2))
        self.adv.columnconfigure(1, weight=1)
        for i, (k, label) in enumerate(ADVANCED):
            ttk.Label(self.adv, text=label).grid(row=i, column=0, sticky="w", pady=1)
            ttk.Entry(self.adv, textvariable=self.v[k]).grid(row=i, column=1, sticky="ew", pady=1)

        self.buttons = ttk.Frame(right, padding=(0, 8)); self.buttons.pack(fill="x")
        for text, cmd in (("New", self.new), ("Save", self.save), ("Delete", self.delete), ("Set default", self.set_default)):
            ttk.Button(self.buttons, text=text, command=cmd).pack(side="left", padx=2)
        tools = ttk.Frame(right); tools.pack(fill="x")
        self.btn_test = ttk.Button(tools, text="Test logins", command=lambda: self.run_job("test"))
        self.btn_explore = ttk.Button(tools, text="Explore", command=lambda: self.run_job("explore"))
        self.btn_test.pack(side="left", padx=2); self.btn_explore.pack(side="left", padx=2)

        out = ttk.LabelFrame(r, text="Results", padding=4); out.pack(fill="both", expand=False, padx=8, pady=(4, 0))
        self.out = ttk.Treeview(out, columns=("detail",), height=9)
        self.out.heading("#0", text="Item"); self.out.heading("detail", text="Detail")
        self.out.column("#0", width=300); self.out.column("detail", width=640)
        self.out.tag_configure("ok", foreground="#2e7d32"); self.out.tag_configure("fail", foreground="#c62828")
        self.out.pack(fill="both", expand=True)
        ttk.Label(r, textvariable=self.status, anchor="w", padding=(8, 3)).pack(fill="x")

    def _toggle_adv(self):
        if self.adv_open.get():
            self.adv.pack(fill="x", before=self.buttons)
        else:
            self.adv.pack_forget()

    # ------------------------------------------------------------------ data
    def store(self):
        return H.load()

    def refresh(self, select=None):
        try:
            s = self.store()
        except H.ConnError as e:
            return self.error(e)
        self.tree.delete(*self.tree.get_children())
        flt = self.v["filter"].get()
        for n, c in sorted(s["connections"].items(), key=lambda x: (H.ENVS.index(x[1]["env"]), x[0])):
            if flt not in ("", "all") and c["env"] != flt:
                continue
            p = H.public(n, c, s)
            self.tree.insert("", "end", iid=n, tags=(c["env"],), values=(
                n, c["env"], c["role"], c.get("release", ""), c["url"], c["user"], p["password"], "★" if p["default"] else ""))
        if select and self.tree.exists(select):
            self.tree.selection_set(select); self.tree.see(select)
        self.say(f"{len(s['connections'])} connection(s); vault: {s.get('vault', {}).get('mode', 'not created yet')}")

    def load_selected(self):
        sel = self.tree.selection()
        if not sel:
            return
        name = sel[0]
        c = self.store()["connections"].get(name)
        if c is None:
            return
        self.current = name
        self.v["name"].set(name)
        for k in ("env", "role", "release") + tuple(k for k, _ in TEXT_FIELDS + ADVANCED):
            self.v[k].set(c.get(k) or ("11.1.2.4" if k == "release" else ""))
        self.pw1.set(""); self.pw2.set("")
        self.pw_state.configure(text="stored (encrypted) - type a new one to change it" if c.get("password") else "MISSING - type it below",
                                foreground="#555" if c.get("password") else "#c62828")
        self.adv_open.set(any(c.get(k) for k, _ in ADVANCED)); self._toggle_adv()

    def new(self):
        self.current = None
        self.tree.selection_remove(self.tree.selection())
        for k in self.v:
            if k != "filter":
                self.v[k].set("")
        self.v["env"].set("dev"); self.v["role"].set("user"); self.v["release"].set("11.1.2.4")
        self.v["url"].set("https://EPM-HOST:19000")
        self.pw1.set(""); self.pw2.set("")
        self.pw_state.configure(text="not set - type it below", foreground="#555")
        self.say("new connection: fill in the form and press Save (suggested names: dev-admin, test-developer, prod-user)")

    def save(self):
        name = self.v["name"].get().strip()
        if self.pw1.get() != self.pw2.get():
            return self.error("the two passwords differ - nothing saved")
        try:
            s = self.store()
            if self.current is None and name in s["connections"]:
                raise H.ConnError(f"connection {name!r} exists already - select it to edit")
            vals = {k: self.v[k].get().strip() or None for k in H.FIELDS}
            if self.current:                                 # an emptied optional field removes the value
                for k, _ in ADVANCED + [("description", "")]:
                    vals[k] = self.v[k].get().strip()
            H.upsert(s, name, vals, old_name=self.current)
            if self.pw1.get():
                H.set_password(s, name, self.pw1.get())
            if not s.get("default"):
                s["default"] = name
            H.save(s)
        except H.ConnError as e:
            return self.error(e)
        finally:
            self.pw1.set(""); self.pw2.set("")
        self.current = name
        self.refresh(select=name)
        missing = not s["connections"][name].get("password")
        self.say(f"saved {name}" + (" - no password stored yet" if missing else ""))

    def delete(self):
        if not self.current:
            return self.error("select a connection first")
        if not messagebox.askyesno("Delete connection", f"Delete {self.current} and its stored password?", parent=self.root):
            return
        s = self.store()
        s["connections"].pop(self.current, None)
        if s.get("default") == self.current:
            s["default"] = None
        H.save(s)
        gone, self.current = self.current, None
        self.refresh(); self.new(); self.say(f"deleted {gone}")

    def set_default(self):
        if not self.current:
            return self.error("select a connection first")
        s = self.store(); s["default"] = self.current; H.save(s)
        self.refresh(select=self.current); self.say(f"default connection: {self.current}")

    # ------------------------------------------------------------------ test / explore in a thread
    def run_job(self, kind):
        if not self.current:
            return self.error("select a connection first")
        name = self.current
        self.btn_test.state(["disabled"]); self.btn_explore.state(["disabled"])
        self.say(f"{'testing' if kind == 'test' else 'exploring'} {name} (read-only) ...")

        def work():
            try:
                self.jobs.put((kind, H.test(name) if kind == "test" else H.explore(name)))
            except Exception as e:                             # shown in the window, never raised in the thread
                self.jobs.put(("error", e))
        threading.Thread(target=work, daemon=True).start()

    def _poll(self):
        try:
            while True:
                kind, payload = self.jobs.get_nowait()
                self.btn_test.state(["!disabled"]); self.btn_explore.state(["!disabled"])
                self.out.delete(*self.out.get_children())
                if kind == "error":
                    self.error(payload)
                elif kind == "test":
                    name, src, checks = payload
                    top = self.out.insert("", "end", text=f"Test - {src}", open=True)
                    for c in checks:
                        self.out.insert(top, "end", text=("OK    " if c["ok"] else "FAIL  ") + c["service"],
                                        values=(c["detail"],), tags=("ok" if c["ok"] else "fail",))
                    bad = sum(not c["ok"] for c in checks)
                    self.say(f"{src}: {len(checks) - bad} ok, {bad} failed")
                else:
                    name, src, tree = payload
                    top = self.out.insert("", "end", text=f"Explore - {src}", open=True)
                    for t in tree:
                        app = self.out.insert(top, "end", text=t["application"], open=True,
                                              values=(f"{len(t['plan_types'])} plan types, {t['forms']} forms",))
                        self.out.insert(app, "end", text="plan types", values=(", ".join(t["plan_types"]),))
                        self.out.insert(app, "end", text="Essbase cubes", values=(", ".join(t["essbase_cubes"]),))
                        self.out.insert(app, "end", text=f"forms ({t['forms']})",
                                        values=(", ".join(t["first_forms"]) + (" ..." if t["forms"] > 10 else ""),))
                    self.say(f"explored {src}")
        except queue.Empty:
            pass
        self.root.after(150, self._poll)

    # ------------------------------------------------------------------ messages
    def say(self, text):
        self.status.set(text)

    def error(self, e):
        self.status.set("Error: " + str(e))
        messagebox.showerror("Hyperion connections", str(e), parent=self.root)


def run_gui():
    root = tk.Tk()
    try:
        ttk.Style(root).theme_use("clam" if root.tk.call("tk", "windowingsystem") == "x11" else ttk.Style(root).theme_use())
    except tk.TclError:
        pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    run_gui()
