"""Aria's desktop window (Tkinter: free, built into Python, light on RAM) + tray icon + hotkeys.

Tabs: Chat, Tasks, Reminders, Projects, Memory, Settings. The status bar always shows what is active: microphone
(voice), camera (RED while it is actually open), window awareness, incognito, local-only, focus session.
Tkinter must only be touched from its own thread, so everything from other threads goes through a queue.
Approvals appear as a Yes/No dialog. The window can be closed to the tray; Quit is in the tray menu."""
import asyncio
import queue
import threading
from datetime import datetime

import config as cfg
import conversation
import db
import dtparse
import memory
import notify
import settings
import vision
from channels.base import Channel


class DesktopChannel(Channel):
    name = "desktop"

    def __init__(self, app):
        self.app = app

    async def say(self, text):
        self.app.post("say", text)

    async def confirm(self, text):
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        self.app.post("confirm", (text, fut, loop))
        return await fut


def _short(dt_text, has_time=True):
    try:
        from briefing import parse_iso
        return dtparse.format_dt(parse_iso(dt_text), not has_time)
    except Exception:
        return dt_text or ""


class DesktopApp:
    def __init__(self, agent, loop, stop_event, voice_trigger=None):
        self.agent, self.loop, self.stop_event, self.voice_trigger = agent, loop, stop_event, voice_trigger
        self.q = queue.Queue()
        self.channel = DesktopChannel(self)
        self.thread = threading.Thread(target=self._run, daemon=True, name="ui")
        self.voice_state = ""

    # ---- called from any thread ----
    def start(self):
        notify.register(self.notify_sink, "desktop")
        self.thread.start()

    def post(self, kind, payload=None):
        self.q.put((kind, payload))

    async def notify_sink(self, text):
        self.post("say", "\U0001F514 " + text)

    def voice_status(self, state, detail=""):
        self.post("voice", (state, detail))

    # ---- everything below runs on the Tk thread ----
    def _run(self):
        self.build()
        self.root.mainloop()

    def build(self):
        import tkinter as tk
        from tkinter import messagebox, scrolledtext, simpledialog, ttk
        self.tk, self.ttk, self.mb, self.sd = tk, ttk, messagebox, simpledialog
        root = self.root = tk.Tk()
        root.title(f"{cfg.ASSISTANT_NAME}")
        root.geometry("760x600")
        root.protocol("WM_DELETE_WINDOW", root.withdraw)          # closing the window keeps Aria running in the tray
        self.status_var = tk.StringVar(value="")
        self.status_label = tk.Label(root, textvariable=self.status_var, anchor="w", padx=8)
        self.status_label.pack(side="bottom", fill="x")
        nb = self.nb = ttk.Notebook(root)
        nb.pack(fill="both", expand=True)
        self.tabs = {}
        for name in ("Chat", "Tasks", "Reminders", "Projects", "Memory", "Settings"):
            frame = ttk.Frame(nb)
            nb.add(frame, text=name)
            self.tabs[name] = frame
        self._build_chat(scrolledtext)
        self.tasks_tree = self._tree("Tasks", ("id", "title", "due", "priority", "status"), (40, 300, 160, 70, 70),
                                     [("Add", self.add_task), ("Done", self.done_task), ("Cancel task", self.cancel_task), ("Refresh", self.refresh_tasks)])
        self.rem_tree = self._tree("Reminders", ("id", "when", "text", "repeat"), (40, 170, 340, 80),
                                   [("Snooze 10 min", self.snooze), ("Cancel", self.cancel_reminder), ("Refresh", self.refresh_reminders)])
        self.mem_tree = self._tree("Memory", ("id", "category", "text"), (40, 100, 520),
                                   [("Add", self.add_memory), ("Edit", self.edit_memory), ("Forget", self.forget_memory), ("Refresh", self.refresh_memory)])
        self._build_projects()
        self._build_settings()
        nb.bind("<<NotebookTabChanged>>", lambda e: self.refresh_all())
        self.refresh_all()
        self.root.after(100, self._poll)
        self.root.after(1000, self._tick_status)
        self._start_tray_and_hotkeys()

    def _build_chat(self, scrolledtext):
        tk, f = self.tk, self.tabs["Chat"]
        self.log = scrolledtext.ScrolledText(f, wrap="word", state="disabled", font=("Segoe UI", 10))
        self.log.pack(fill="both", expand=True, padx=6, pady=6)
        self.log.tag_config("you", foreground="#1a5fb4")
        self.log.tag_config("aria", foreground="#26a269")
        row = tk.Frame(f)
        row.pack(fill="x", padx=6, pady=(0, 6))
        self.entry = tk.Entry(row, font=("Segoe UI", 11))
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", self.send)
        tk.Button(row, text="Send", command=self.send).pack(side="left", padx=4)
        if self.voice_trigger:
            tk.Button(row, text="\U0001F3A4 Speak", command=self.voice_trigger).pack(side="left")
        self.append("Aria", f"Hi, I'm {cfg.ASSISTANT_NAME}. Type here, or press {cfg.HOTKEY} from anywhere.")

    def _tree(self, tab, columns, widths, buttons):
        tk, ttk, f = self.tk, self.ttk, self.tabs[tab]
        tree = ttk.Treeview(f, columns=columns, show="headings", selectmode="browse")
        for c, w in zip(columns, widths):
            tree.heading(c, text=c)
            tree.column(c, width=w, anchor="w")
        tree.pack(fill="both", expand=True, padx=6, pady=6)
        bar = tk.Frame(f)
        bar.pack(fill="x", padx=6, pady=(0, 6))
        for label, fn in buttons:
            tk.Button(bar, text=label, command=fn).pack(side="left", padx=2)
        return tree

    def _build_projects(self):
        tk, f = self.tk, self.tabs["Projects"]
        self.proj_list = tk.Listbox(f, height=8)
        self.proj_list.pack(fill="x", padx=6, pady=6)
        self.proj_list.bind("<<ListboxSelect>>", lambda e: self.show_project())
        self.proj_text = tk.Text(f, wrap="word", state="disabled")
        self.proj_text.pack(fill="both", expand=True, padx=6, pady=(0, 6))

    def _build_settings(self):
        tk, ttk, f = self.tk, self.ttk, self.tabs["Settings"]
        self.setting_vars = {}
        canvas = tk.Canvas(f)
        inner = tk.Frame(canvas)
        sb = tk.Scrollbar(f, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        for r in settings.describe_all():
            row = tk.Frame(inner)
            row.pack(fill="x", padx=6, pady=1)
            tk.Label(row, text=("\U0001F512 " if r["sensitive"] else "") + r["key"], width=28, anchor="w").pack(side="left")
            if r["type"] == "bool":
                var = tk.BooleanVar(value=bool(r["value"]))
                tk.Checkbutton(row, variable=var).pack(side="left")
            elif r["type"] == "choice":
                var = tk.StringVar(value=str(r["value"]))
                ttk.Combobox(row, textvariable=var, values=r["choices"], width=18, state="readonly").pack(side="left")
            else:
                var = tk.StringVar(value=str(r["value"]))
                tk.Entry(row, textvariable=var, width=22).pack(side="left")
            tk.Label(row, text=r["description"], anchor="w", fg="#666").pack(side="left", padx=8)
            self.setting_vars[r["key"]] = (var, r)
        tk.Button(inner, text="Save settings", command=self.save_settings).pack(pady=8)

    # ---- chat ----
    def append(self, who, text):
        self.log.configure(state="normal")
        self.log.insert("end", f"{who}: ", "you" if who == "You" else "aria")
        self.log.insert("end", f"{text}\n\n")
        self.log.configure(state="disabled")
        self.log.see("end")

    def send(self, event=None):
        text = self.entry.get().strip()
        if not text:
            return
        self.entry.delete(0, "end")
        self.append("You", text)
        self.voice_state = "thinking"

        async def go():
            try:
                reply = await self.agent.run(text, self.channel)
            except Exception as e:
                reply = f"Sorry, something went wrong: {e}"
            self.post("say", reply)
            self.post("voice", ("idle", ""))
        asyncio.run_coroutine_threadsafe(go(), self.loop)

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
        self.entry.focus_force()

    def _poll(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "say":
                    self.append(cfg.ASSISTANT_NAME, payload)
                    self.refresh_all()
                elif kind == "voice":
                    state, detail = payload
                    self.voice_state = state if state != "idle" else ""
                    if state == "error":
                        self.append(f"{cfg.ASSISTANT_NAME} (voice)", detail)
                    elif state == "thinking" and detail and detail != "transcribing":
                        self.append("You (voice)", detail)
                elif kind == "confirm":
                    text, fut, loop = payload
                    self.show_window()
                    ok = self.mb.askyesno("Aria needs your approval", text, parent=self.root)
                    loop.call_soon_threadsafe(lambda f=fut, v=ok: f.done() or f.set_result(v))
                elif kind == "show":
                    self.show_window()
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    # ---- status bar: always shows what is active ----
    def status_text(self):
        parts = []
        if vision.STATE["camera"]:
            parts.append("\U0001F4F7 CAMERA ACTIVE")
        if vision.STATE["screen"]:
            parts.append("\U0001F5A5 CAPTURING SCREEN")
        if settings.get("voice.enabled"):
            parts.append("\U0001F3A4 voice on" + (f" ({self.voice_state})" if self.voice_state else ""))
        if settings.get("awareness.enabled"):
            parts.append("window awareness on")
        if not settings.get("conversation.save"):
            parts.append("incognito")
        if settings.get("llm.local_only"):
            parts.append("local models only")
        if db.rows("SELECT 1 FROM focus_sessions WHERE ended_at IS NULL LIMIT 1"):
            parts.append("focus session")
        return "   |   ".join(parts) or "idle - camera, microphone and screen are off"

    def _tick_status(self):
        self.status_var.set(self.status_text())
        self.status_label.configure(fg="#c01c28" if (vision.STATE["camera"] or vision.STATE["screen"]) else "#333")
        self.root.after(1000, self._tick_status)

    # ---- tabs ----
    def refresh_all(self):
        for fn in (self.refresh_tasks, self.refresh_reminders, self.refresh_memory, self.refresh_projects):
            try:
                fn()
            except Exception as e:
                print("[ui] refresh error:", e)

    def _fill(self, tree, rows):
        tree.delete(*tree.get_children())
        for r in rows:
            tree.insert("", "end", values=r)

    def _selected_id(self, tree):
        sel = tree.selection()
        if not sel:
            self.mb.showinfo("Aria", "Select a row first.")
            return None
        return int(tree.item(sel[0])["values"][0])

    def _report(self, result):
        if str(result).startswith(("NEEDS CLARIFICATION", "ERROR", "No ", "REFUSED")):
            self.mb.showwarning("Aria", str(result))
        self.refresh_all()

    def refresh_tasks(self):
        rows = db.rows("SELECT * FROM tasks WHERE status IN ('todo','doing') ORDER BY due IS NULL, due")
        self._fill(self.tasks_tree, [(t["id"], t["title"], _short(t["due"], t["due_has_time"]) if t["due"] else "", t["priority"], t["status"]) for t in rows])

    def refresh_reminders(self):
        rows = db.rows("SELECT * FROM reminders WHERE done=0 ORDER BY due")
        self._fill(self.rem_tree, [(r["id"], _short(r["due"]), r["text"], r["repeat"]) for r in rows])

    def refresh_memory(self):
        self._fill(self.mem_tree, [(m["id"], m["category"], m["text"]) for m in memory.list_all(None, 300)])

    def refresh_projects(self):
        self.proj_list.delete(0, "end")
        for p in db.rows("SELECT name, status FROM projects ORDER BY last_worked DESC"):
            self.proj_list.insert("end", f"{p['name']}  [{p['status']}]")

    def show_project(self):
        sel = self.proj_list.curselection()
        if not sel:
            return
        from tools.project_tools import project_context
        name = self.proj_list.get(sel[0]).rsplit("  [", 1)[0]
        text = project_context(name)
        self.proj_text.configure(state="normal")
        self.proj_text.delete("1.0", "end")
        self.proj_text.insert("end", text)
        self.proj_text.configure(state="disabled")

    def add_task(self):
        from tools.tasks_tools import add_task
        title = self.sd.askstring("New task", "What needs doing?", parent=self.root)
        if title:
            due = self.sd.askstring("Deadline", "When is it due? (e.g. tomorrow at 5pm, friday). Leave blank for none.", parent=self.root) or ""
            self._report(add_task(title, due))

    def done_task(self):
        from tools.tasks_tools import complete_task
        tid = self._selected_id(self.tasks_tree)
        if tid:
            self._report(complete_task(tid))

    def cancel_task(self):
        from tools.tasks_tools import cancel_task
        tid = self._selected_id(self.tasks_tree)
        if tid and self.mb.askyesno("Cancel task", "Cancel this task?", parent=self.root):
            self._report(cancel_task(tid))

    def snooze(self):
        from tools.reminders import snooze_reminder
        rid = self._selected_id(self.rem_tree)
        if rid:
            self._report(snooze_reminder(rid, 10))

    def cancel_reminder(self):
        from tools.reminders import cancel_reminder
        rid = self._selected_id(self.rem_tree)
        if rid:
            self._report(cancel_reminder(rid))

    def add_memory(self):
        text = self.sd.askstring("Remember", "What should Aria remember?", parent=self.root)
        if not text:
            return
        cat = self.sd.askstring("Category", f"Category ({', '.join(memory.CATEGORIES)})", initialvalue="other", parent=self.root) or "other"
        status, row = memory.check(text)
        if status == "duplicate":
            self.mb.showinfo("Aria", f"Already remembered (#{row['id']}).")
        else:
            try:
                memory.add(text, cat, source="user")
            except ValueError as e:
                self.mb.showwarning("Aria", str(e))
        self.refresh_memory()

    def edit_memory(self):
        mid = self._selected_id(self.mem_tree)
        if mid:
            old = memory.get(mid)
            text = self.sd.askstring("Edit memory", "Change it to:", initialvalue=old["text"] if old else "", parent=self.root)
            if text:
                memory.update(mid, text)
                self.refresh_memory()

    def forget_memory(self):
        mid = self._selected_id(self.mem_tree)
        if mid and self.mb.askyesno("Forget", "Permanently forget this memory?", parent=self.root):
            memory.remove(mid)
            self.refresh_memory()

    def save_settings(self):
        changed, errors = [], []
        for key, (var, meta) in self.setting_vars.items():
            new = var.get()
            if str(new).lower() == str(meta["value"]).lower() or (meta["type"] == "bool" and bool(new) == bool(meta["value"])):
                continue
            if meta["sensitive"] and not self.mb.askyesno("Privacy setting", f"Change {key} to {new}?\n{meta['description']}", parent=self.root):
                continue
            try:
                settings.set_value(key, new)
                changed.append(key)
            except ValueError as e:
                errors.append(str(e))
        for key in changed:                     # remember the new values as the baseline
            meta = self.setting_vars[key][1]
            meta["value"] = settings.get(key)
        self.mb.showinfo("Aria", ("Saved: " + ", ".join(changed) if changed else "Nothing changed.") + (("\n\n" + "\n".join(errors)) if errors else ""))

    # ---- tray + hotkeys ----
    def _start_tray_and_hotkeys(self):
        try:
            import keyboard
            keyboard.add_hotkey(cfg.HOTKEY, lambda: self.post("show"))
            if self.voice_trigger:
                keyboard.add_hotkey(cfg.VOICE_HOTKEY, self.voice_trigger)
        except Exception as e:
            print("[ui] hotkeys not available:", e)
        try:
            import pystray
            from PIL import Image, ImageDraw
            img = Image.new("RGB", (64, 64), "black")
            ImageDraw.Draw(img).ellipse((10, 10, 54, 54), fill="white")

            def quit_app(icon, item):
                icon.stop()
                self.loop.call_soon_threadsafe(self.stop_event.set)
            icon = pystray.Icon("aria", img, cfg.ASSISTANT_NAME, menu=pystray.Menu(
                pystray.MenuItem("Open", lambda i, m: self.post("show"), default=True), pystray.MenuItem("Quit", quit_app)))
            threading.Thread(target=icon.run, daemon=True).start()
        except Exception as e:
            print("[ui] tray icon not available:", e)
