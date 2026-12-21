from __future__ import annotations

import asyncio
import os
import sys
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import ttk, messagebox
from time import monotonic

from diagnostics import configure, debug, describe_error, span
from miner import BrowserStartError, Kick, KickError, Miner, channel, CAMPAIGNS, failure_label

DATA = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "KickDropsMiner"
BG, PANEL, FG, DIM, GREEN = "#101315", "#1a1f22", "#f3f5f6", "#a9b5b9", "#62ef59"


class App:
    def __init__(self, root):
        self.root = root
        self.kick = Kick()
        self.kick.log = self.log
        self.miner = Miner(self.kick, self.log, lambda text: self.status.set(text))
        self.items = {}
        self.queue = []
        self.preferred = ""
        self.busy = self.closing = False
        self.next_check = self.next_sync = 0
        self.restarts = 0
        self.job = None
        self.auto = tk.BooleanVar(value=True)
        self.status = tk.StringVar(value="Sign in to Kick to get started. Already signed in? Click Refresh.")
        self.detail = tk.StringVar(value="Select a campaign to see its rewards.")
        self.count = tk.StringVar(value="ACTIVE CAMPAIGNS")
        root.title("Kick Drops Miner 1.3.1")
        root.geometry("1010x710")
        root.minsize(925, 630)
        root.configure(bg=BG, padx=22, pady=18)
        root.protocol("WM_DELETE_WINDOW", self.exit)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(3, weight=3)
        root.rowconfigure(5, weight=1)
        root.option_add("*Font", "{Segoe UI} 10")
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", background=BG, foreground=FG, font=("Segoe UI", 10))
        style.configure("TButton", background="#293136", borderwidth=0, padding=(12, 8))
        style.map("TButton", background=[("active", "#354046")], foreground=[("disabled", "#839093")])
        style.configure("Go.TButton", background=GREEN, foreground=BG, font=("Segoe UI", 10, "bold"))
        style.map("Go.TButton", background=[("disabled", "#293136"), ("active", "#91ff82")])
        style.map("TCheckbutton", background=[("active", BG)])
        style.configure("TEntry", fieldbackground=PANEL, padding=7, insertcolor=FG)
        style.map("TCombobox", fieldbackground=[("disabled", PANEL), ("readonly", PANEL)],
                  foreground=[("disabled", DIM), ("readonly", FG)])
        root.option_add("*TCombobox*Listbox.background", PANEL)
        root.option_add("*TCombobox*Listbox.foreground", FG)
        style.configure("Treeview", background=PANEL, fieldbackground=PANEL, rowheight=30,
                        borderwidth=0, lightcolor=PANEL, darkcolor=PANEL)
        style.configure("Treeview.Heading", foreground=DIM, background="#242b2e", relief="flat", padding=5)
        style.map("Treeview.Heading", background=[("active", "#323e40")])
        style.map("Treeview", background=[("selected", "#235237")], foreground=[("selected", FG)])
        style.configure("Horizontal.TProgressbar", background=GREEN, troughcolor=PANEL,
                        borderwidth=0, lightcolor=GREEN, darkcolor=GREEN)
        head = ttk.Frame(root)
        head.grid(row=0, sticky="ew")
        ttk.Label(head, text="KICK", foreground=GREEN, font=("Segoe UI Black", 20)).pack(side="left")
        ttk.Label(head, text=" Drops Miner", font=("Segoe UI Semibold", 18)).pack(side="left")
        self.buttons = []
        for label, func in (("Link account", self.link), ("Refresh", self.refresh),
                            ("Sign in", self.login)):
            button = ttk.Button(head, text=label, command=lambda f=func: self.schedule(f))
            button.pack(side="right", padx=(7, 0))
            self.buttons.append(button)
        self.browser_choice = ttk.Combobox(head, state="readonly", width=13,
                                           values=("Automatic", "Edge", "Chrome"))
        self.browser_choice.current(2)
        self.kick.browser_choice = "chrome"
        self.browser_choice.pack(side="right", padx=6)
        self.browser_choice.bind("<<ComboboxSelected>>", self.select_browser)
        ttk.Label(root, textvariable=self.status, foreground=GREEN, wraplength=780).grid(
            row=1, sticky="w", pady=(8, 16))
        bar = ttk.Frame(root)
        bar.grid(row=2, sticky="ew", pady=(0, 7))
        ttk.Label(bar, textvariable=self.count, font=("Segoe UI", 9, "bold")).pack(side="left")
        ttk.Button(bar, text="Debug log", command=self.show_debug).pack(side="right")
        ttk.Label(bar, text="Ctrl + click to queue multiple campaigns  ", foreground=DIM).pack(side="right")
        self.table = self.table_view(3, [("Game", 120), ("Campaign", 230), ("Overall progress", 200),
                                          ("Channels", 110), ("Ends (local)", 145), ("Queue", 65)], 5)
        self.table.bind("<<TreeviewSelect>>", self.details)
        ttk.Label(root, textvariable=self.detail, foreground=DIM).grid(row=4, sticky="ew", pady=(10, 6))
        self.loot = self.table_view(5, [("Reward", 320), ("Progress", 110),
                                        ("Earned / required", 210), ("Status", 175)], 4)
        self.progress = ttk.Progressbar(root)
        self.progress.grid(row=6, sticky="ew", pady=9)
        actions = ttk.Frame(root)
        actions.grid(row=7, sticky="ew", pady=(2, 10))
        ttk.Label(actions, text="First channel (optional)").pack(side="left")
        self.slug = ttk.Entry(actions, width=19)
        self.slug.pack(side="left", padx=10)
        ttk.Checkbutton(actions, text="Auto-claim rewards", variable=self.auto).pack(side="left")
        self.go = ttk.Button(actions, text="Start", style="Go.TButton", command=self.start)
        self.go.pack(side="right")
        self.halt = ttk.Button(actions, text="Stop", command=self.cancel)
        self.halt.pack(side="right", padx=8)
        self.history = tk.Text(root, bg=PANEL, fg=DIM, relief="flat", padx=10, pady=6,
                               height=4, wrap="word", state="disabled", width=50)
        self.history.grid(row=8, sticky="ew")
        self.log("Chrome is recommended. Do not watch another Kick stream on this account while the miner is running.")
        self.log("Playback runs in the background. Watch time syncs with Kick about every two minutes.")
        self.controls()

    def table_view(self, row, columns, height):
        frame = ttk.Frame(self.root)
        frame.grid(row=row, sticky="nsew")
        table = ttk.Treeview(frame, columns=[c for c, _ in columns], show="headings", height=height)
        for label, width in columns:
            table.heading(label, text=label, anchor="w")
            table.column(label, width=width, minwidth=40)
        scroll = ttk.Scrollbar(frame, command=table.yview)
        table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        table.pack(fill="both", expand=True)
        return table

    def show_debug(self):
        path = DATA / "kick-debug.log"
        window = tk.Toplevel(self.root)
        window.title("Kick Drops Miner • Debug log")
        window.geometry("980x570")
        window.configure(bg=BG, padx=14, pady=14)
        toolbar = ttk.Frame(window)
        toolbar.pack(fill="x", pady=(0, 10))
        ttk.Label(toolbar, text=r"%LOCALAPPDATA%\KickDropsMiner\kick-debug.log", foreground=DIM).pack(side="left")
        box = tk.Text(window, font=("Consolas", 10), wrap="word", bg=PANEL, fg=FG,
                      relief="flat", padx=8, pady=8)
        scroll = ttk.Scrollbar(window, command=box.yview)
        box.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        box.pack(fill="both", expand=True)

        def refresh():
            try:
                with path.open("r", encoding="utf-8", errors="replace") as stream:
                    lines = stream.readlines()[-400:]
            except OSError:
                lines = ["Could not read the debug log."]
            box.configure(state="normal")
            box.delete("1.0", "end")
            box.insert("end", "".join(lines))
            box.see("end")
            box.configure(state="disabled")

        def copy():
            refresh()
            self.root.clipboard_clear()
            self.root.clipboard_append(box.get("1.0", "end-1c"))

        ttk.Button(toolbar, text="Copy", command=copy).pack(side="right")
        ttk.Button(toolbar, text="Refresh", command=refresh).pack(side="right", padx=6)
        refresh()

    def log(self, text):
        self.history.configure(state="normal")
        self.history.insert("end", f"{datetime.now():%H:%M:%S}   {text}\n")
        if int(self.history.index("end").split(".")[0]) > 300:
            self.history.delete("1.0", "2.0")
        self.history.see("end")
        self.history.configure(state="disabled")

    def render(self):
        for key in self.table.get_children():
            if key not in self.items:
                self.table.delete(key)
        for i, (key, c) in enumerate(self.items.items()):
            allowed = ", ".join(c.allowed) if c.allowed else "Any eligible"
            position = self.queue.index(key) + 1 if key in self.queue else ""
            done, pct = c.rewards[-1].progress(c.minutes)
            values = (c.game, c.name, f"{pct}%  •  {done}/{c.goal} min", allowed,
                      c.ends.astimezone().strftime("%Y-%m-%d %H:%M"), position)
            if self.table.exists(key):
                self.table.item(key, values=values)
                self.table.move(key, "", i)
            else:
                self.table.insert("", i, iid=key, values=values)
        self.count.set(f"ACTIVE CAMPAIGNS   {len(self.items)}" + (
            f"     •     Last sync   {self.last_sync}" if hasattr(self, "last_sync") else ""))
        self.details()

    def details(self, event=None):
        keys = self.table.selection()
        self.loot.delete(*self.loot.get_children())
        self.progress["value"] = 0
        c = self.items.get(self.table.focus()) if self.table.focus() in keys else None
        if not c and keys:
            c = self.items.get(keys[0])
        if not c:
            self.detail.set("Select a campaign to see its rewards.")
            return
        hint = "Link your game account" if c.needs_link else f"Rewards: {len(c.rewards)}"
        self.detail.set(f"{c.game}  •  {hint}    |    {'Final drop' if c.complete else 'Next drop'} – {c.summary}")
        self.progress["value"] = c.next_reward.progress(c.minutes)[1]
        for r in c.rewards:
            done, pct = r.progress(c.minutes)
            state = "Claimed" if r.claimed else "Ready to claim" if c.minutes >= r.minutes else f"{r.minutes-c.minutes} min left"
            row = self.loot.insert("", "end", values=(r.name, f"{pct}%", f"{done} / {r.minutes} min", state))
            if r == c.next_reward:
                self.loot.see(row)

    def controls(self):
        self.browser_choice.configure(state="disabled" if self.queue or self.busy else "readonly")
        for i, b in enumerate(self.buttons):
            b.configure(state="disabled" if self.busy or (self.queue and i != 1) else "normal")
        self.go.configure(state="disabled" if self.busy or self.queue else "normal")
        self.halt.configure(state="normal" if self.queue else "disabled")
        self.slug.configure(state="disabled" if self.queue else "normal")

    def select_browser(self, event=None):
        self.kick.browser_choice = ("auto", "msedge", "chrome")[self.browser_choice.current()]
        self.items.clear()
        self.render()
        self.schedule(self.change_browser)

    async def change_browser(self):
        await self.kick.close()
        self.status.set("Browser changed. Click Sign in or Refresh to continue.")

    async def login(self):
        self.status.set("Opening Kick in a separate window…")
        if self.kick.visible and self.kick.browser and self.kick.page in self.kick.browser.tabs:
            await self.kick.page.activate()
        else:
            await self.kick.close()
            await self.kick.open(DATA / "Browser", visible=True)
        self.status.set("Once you sign in, click Refresh. The sign-in window will close.")

    async def link(self):
        if self.kick.page is None or not self.kick.visible:
            await self.login()
        await self.kick.browser.get(CAMPAIGNS, new_tab=True)
        self.status.set("Select the game on the Kick campaigns page and click Connect.")

    async def refresh(self):
        self.status.set("Updating campaigns and watch time…")
        await self.background()
        self.items = await self.kick.load(force=True)
        self.last_sync = datetime.now().strftime("%H:%M:%S")
        self.next_sync = monotonic() + 120
        self.render()
        if self.queue:
            self.next_check = 0
        else:
            self.status.set("Select the campaigns you want to watch, then click Start."
                            if self.items else "No timed campaigns are currently available.")

    async def background(self):
        if self.kick.page is None or self.kick.visible:
            await self.kick.close()
            await self.kick.open(DATA / "Browser")

    def start(self):
        keys = list(self.table.selection())
        if not keys:
            self.status.set("Select at least one campaign first.")
            return
        value = self.slug.get().strip()
        self.preferred = channel(value)
        if value and not self.items[keys[0]].accepts(self.preferred):
            self.status.set("Check the channel name and its eligibility for the first campaign, or leave the field blank.")
            return
        self.queue = keys
        self.restarts = 0
        self.next_check = self.next_sync = 0
        self.render()
        self.controls()
        self.log(f"Queued {len(keys)} campaign(s), earliest deadline first.")

    async def check(self):
        if monotonic() >= self.next_sync:
            await self.background()
            self.items = await self.kick.load()
            self.last_sync = datetime.now().strftime("%H:%M:%S")
            self.next_sync = monotonic() + 120
            self.render()
        while self.queue:
            c = self.items.get(self.queue[0])
            if not c:
                await self.miner.stop()
                self.log("This campaign is no longer active.")
            else:
                if c.complete:
                    await self.miner.stop()
                if self.auto.get() and (c.ready or self.miner.pending):
                    try:
                        await self.miner.claim(c)
                        if c.ready and c.complete:
                            self.next_sync = 0
                            self.status.set("Waiting for Kick to confirm the claim. If it stalls, check your linked account.")
                            return
                    except KickError as exc:
                        self.log(f"{exc} Check your Kick inventory.")
                        if c.complete:
                            self.log("Claim your reward in the Kick inventory.")
                if not c.complete:
                    self.status.set(f"{c.game} • {c.summary} • Checking channel…")
                    state = await self.miner.tick(c, self.preferred)
                    self.status.set(f"{c.game} • {c.summary} • {state}")
                    if self.miner.current and self.restarts:
                        self.log(f"Reconnected. Resuming playback • {self.miner.current}")
                        self.restarts = 0
                    if not self.miner.current and len(self.queue) > 1:
                        self.queue.append(self.queue.pop(0))
                        self.preferred = ""
                        self.render()
                        self.log("No eligible stream is live. Trying the next campaign.")
                    return
                self.log(f"Completed – {c.name}" + (" • Claim manually in your inventory." if c.ready else ""))
            self.queue.pop(0)
            self.preferred = ""
            self.render()
        self.status.set("Queue finished. Check your Kick inventory to confirm your rewards.")

    async def restart_connection(self, exc):
        self.restarts += 1
        delay = (5, 15, 30, 60)[min(self.restarts - 1, 3)]
        debug.error("RESTART | operation=%s channel=%s attempt=%d delay=%ds queue=%d | %s",
                    self.kick.operation, self.miner.current or "-", self.restarts, delay,
                    len(self.queue), describe_error(exc))
        reason = str(exc) if isinstance(exc, ConnectionError) else failure_label(exc)
        self.log(f"{self.kick.operation} • {reason[:150]} • Restarting the background browser.")
        self.status.set("Connection lost. Stopping playback…")
        # Closing the dedicated browser stops all its tabs, even if a tab is unresponsive.
        self.miner.current = ""
        try:
            await asyncio.wait_for(self.kick.close(), 12)
        except Exception as stop_error:
            self.log(f"Could not close the browser • {type(stop_error).__name__}")
        if self.queue and not self.closing:
            self.next_sync = 0
            self.next_check = monotonic() + delay
            msg = f"Retrying in {delay} seconds • Your queue is intact."
            self.status.set(msg)
            self.log(msg)

    async def run_action(self, func):
        try:
            if self.queue and func in (self.check, self.refresh):
                if self.restarts and self.kick.page is None:
                    self.status.set("Reconnecting to Kick in the background…")
                label = "Queue check" if func == self.check else "Manual refresh"
                with span(f"{label} | restarts={self.restarts}", 100):
                    await asyncio.wait_for(func(), 100)
                if func == self.check:
                    self.next_check = monotonic() + (24 if self.miner.current else 5)
            else:
                with span(f"UI {func.__name__}"):
                    await func()
        except BrowserStartError as exc:
            self.queue.clear()
            self.miner.current = ""
            self.render()
            self.status.set(str(exc))
            self.log(str(exc))
        except KickError as exc:
            self.status.set(str(exc))
            self.log(str(exc))
        except Exception as exc:
            if self.queue and func in (self.check, self.refresh):
                await self.restart_connection(exc)
            else:
                msg = f"{self.kick.operation} • {failure_label(exc)}. Check your browser and internet connection."
                self.status.set(msg)
                self.log(msg)
        finally:
            if self.job is asyncio.current_task():
                self.busy = False
                self.controls()

    def schedule(self, func):
        if self.busy or self.closing:
            return
        self.busy = True
        self.controls()
        self.job = asyncio.create_task(self.run_action(func))

    def cancel(self):
        self.queue.clear()
        self.restarts = 0
        if self.job and not self.job.done():
            self.job.cancel()
        self.busy = False
        self.schedule(self.stop)

    async def stop(self):
        await self.miner.stop()
        self.render()
        self.status.set("Stopped. Your browser session is still signed in.")

    def exit(self):
        self.closing = True

    async def run(self):
        try:
            while not self.closing:
                self.root.update()
                if self.queue and not self.busy and monotonic() >= self.next_check:
                    self.next_check = monotonic() + 24
                    self.schedule(self.check)
                await asyncio.sleep(.05)
        finally:
            self.root.withdraw()
            if self.job:
                self.job.cancel()
                await asyncio.gather(self.job, return_exceptions=True)
            await self.kick.close()
            self.root.destroy()


async def self_test(browser=False):
    """Verify the packaged UI and log. Browser launch is an optional extra check."""
    import zendriver
    import tempfile
    root = tk.Tk()
    root.withdraw()
    app = App(root)
    app.render()
    root.update()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        path = configure(Path(tmp))
        handler = debug.handlers[-1]
        try:
            with span("Debug self-test"):
                debug.info("Diagnostics ready")
            if "OK Debug self-test" not in path.read_text(encoding="utf-8"):
                raise RuntimeError("Debug log write failed")
            if not callable(zendriver.start):
                raise RuntimeError("Browser driver unavailable")
            if browser:
                await app.kick.open(Path(tmp), test=True)
                if await app.kick.page.evaluate("document.title") != "Kick test":
                    raise RuntimeError("Browser test failed")
        finally:
            try:
                await app.kick.close()
            finally:
                debug.removeHandler(handler)
                handler.close()
                root.destroy()


def main():
    if "--self-test" in sys.argv or "--browser-test" in sys.argv:
        try:
            asyncio.run(self_test(browser="--browser-test" in sys.argv))
        except Exception:
            import traceback
            Path("kick-test-error.log").write_text(traceback.format_exc(), encoding="utf-8")
            sys.exit(1)
        return
    DATA.mkdir(parents=True, exist_ok=True)
    with (DATA / "app.lock").open("a+b") as lock:
        if sys.platform == "win32":
            import msvcrt
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                messagebox.showinfo("Kick Drops Miner", "Kick Drops Miner is already running.")
                return
        try:
            configure(DATA)
        except OSError:
            messagebox.showwarning("Kick Drops Miner", "Unable to write the debug log. The app will continue without file logging.")
        app = App(tk.Tk())
        try:
            asyncio.run(app.run())
        finally:
            debug.info("=== Exit ===")


if __name__ == "__main__":
    from multiprocessing import freeze_support
    freeze_support()
    main()
