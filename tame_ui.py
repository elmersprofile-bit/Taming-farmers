#!/usr/bin/env python3
"""Tkinter control window for the Taming.io reindeer helper.

Start it with run_tame.bat on Windows, or:
    python tame_ui.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any, Optional

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError:
    raise SystemExit(
        "tkinter is missing. Use the normal python.org Windows Python, which includes tkinter."
    )

import tame_from_port as tf

POLL_MS = 100
MAP_W = 250
MAP_H = 150


class TameUI:
    def __init__(self, root: "tk.Tk") -> None:
        self.root = root
        root.title("Taming.io Reindeer Helper")
        root.minsize(660, 660)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.worker: Optional[Any] = None
        self._shown_error = False
        self._last_event_key: Optional[str] = None
        self._seen_logged: set[str] = set()
        self._version_warned = False
        self._last_warning = ""
        self.inputs: list[ttk.Entry] = []

        self.port_var = tk.StringVar(value=str(tf.DEFAULT_PORT))
        self.delay_var = tk.StringVar(value="3")
        self.q_var = tk.StringVar(value="0.12")
        self.deadzone_var = tk.StringVar(value="35")
        self.tame_radius_var = tk.StringVar(value="70")
        self.still_time_var = tk.StringVar(value="1.5")
        self.still_radius_var = tk.StringVar(value="12")
        self.stuck_time_var = tk.StringVar(value="2.5")
        self.sidestep_var = tk.StringVar(value="0.30")
        self.smooth_var = tk.StringVar(value="3")
        self.lead_var = tk.StringVar(value="0.05")
        self.spam_var = tk.StringVar(value="q")
        self.center_offset_var = tk.StringVar(value="0,0")
        self.patrol_after_var = tk.StringVar(value="8")
        self.patrol_tap_var = tk.StringVar(value="0.45")
        self.focus_var = tk.BooleanVar(value=True)
        self.patrol_var = tk.BooleanVar(value=False)
        self.record_var = tk.BooleanVar(value=False)

        main = ttk.Frame(root, padding=10)
        main.grid(row=0, column=0, sticky="nsew")
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        main.columnconfigure(0, weight=1)

        # Status
        status_frame = ttk.LabelFrame(main, text="Status", padding=8)
        status_frame.grid(row=0, column=0, sticky="ew")
        status_frame.columnconfigure(0, weight=1)

        self.status_label = tk.Label(
            status_frame,
            text="Stopped",
            font=("Segoe UI", 13, "bold"),
            fg="#555555",
            anchor="w",
            justify="left",
            wraplength=610,
        )
        self.status_label.grid(row=0, column=0, sticky="w")

        self.detail_label = tk.Label(
            status_frame,
            text="Press Start. Then click the Taming.io window during the countdown.",
            justify="left",
            anchor="w",
            wraplength=610,
            font=("Segoe UI", 10),
        )
        self.detail_label.grid(row=1, column=0, sticky="w", pady=(4, 0))

        self.port_label = tk.Label(
            status_frame,
            text=f"Local port {tf.DEFAULT_PORT}: not running",
            justify="left",
            anchor="w",
            font=("Segoe UI", 10),
            fg="#555555",
        )
        self.port_label.grid(row=2, column=0, sticky="w", pady=(2, 0))

        self.diag_label = tk.Label(
            status_frame,
            text="Diagnostics appear here while running or replaying.",
            justify="left",
            anchor="w",
            wraplength=610,
            font=("Segoe UI", 9),
            fg="#374151",
        )
        self.diag_label.grid(row=3, column=0, sticky="w", pady=(2, 0))

        # Settings
        settings = ttk.LabelFrame(main, text="Settings", padding=8)
        settings.grid(row=1, column=0, sticky="ew", pady=(8, 0))

        def add_entry(row: int, col: int, label: str, var: tk.StringVar, width: int = 8) -> None:
            ttk.Label(settings, text=label).grid(
                row=row, column=col, sticky="w", padx=(0, 4), pady=2
            )
            entry = ttk.Entry(settings, textvariable=var, width=width)
            entry.grid(row=row, column=col + 1, sticky="w", padx=(0, 18), pady=2)
            self.inputs.append(entry)

        add_entry(0, 0, "Port", self.port_var)
        add_entry(0, 2, "Start delay (s)", self.delay_var)
        add_entry(1, 0, "Q interval (s)", self.q_var)
        add_entry(1, 2, "Deadzone (px)", self.deadzone_var)
        add_entry(2, 0, "Tame radius (px)", self.tame_radius_var)
        add_entry(2, 2, "Still time (s)", self.still_time_var)
        add_entry(3, 0, "Still radius (px)", self.still_radius_var)
        add_entry(3, 2, "Stuck time (s)", self.stuck_time_var)
        add_entry(4, 0, "Sidestep hold (s)", self.sidestep_var)
        add_entry(4, 2, "Smooth samples", self.smooth_var)
        add_entry(5, 0, "Lead time (s)", self.lead_var)
        add_entry(5, 2, "Spam key", self.spam_var)
        add_entry(6, 0, "Center offset X,Y", self.center_offset_var, width=12)
        add_entry(6, 2, "Patrol after (s)", self.patrol_after_var)
        add_entry(7, 0, "Patrol tap (s)", self.patrol_tap_var)

        ttk.Checkbutton(
            settings,
            text="Pause keys when Taming.io is not the active window",
            variable=self.focus_var,
        ).grid(row=8, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Checkbutton(
            settings,
            text="Patrol when no reindeer is found",
            variable=self.patrol_var,
        ).grid(row=8, column=2, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Checkbutton(
            settings,
            text="Record packets to reindeer_log.jsonl",
            variable=self.record_var,
        ).grid(row=9, column=0, columnspan=4, sticky="w", pady=(2, 0))

        # Buttons
        buttons = ttk.Frame(main)
        buttons.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.start_btn = ttk.Button(buttons, text="Start", command=self.on_start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(
            buttons, text="Stop (F8)", command=self.on_stop, state="disabled"
        )
        self.stop_btn.pack(side="left", padx=(8, 0))
        self.replay_btn = ttk.Button(buttons, text="Replay...", command=self.on_replay)
        self.replay_btn.pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="Close", command=self.on_close).pack(side="right")

        # Live map and event log
        live_frame = ttk.LabelFrame(main, text="Live view", padding=6)
        live_frame.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        self.map_canvas = tk.Canvas(
            live_frame,
            width=MAP_W,
            height=MAP_H,
            bg="#111827",
            highlightthickness=1,
            highlightbackground="#374151",
        )
        self.map_canvas.pack(side="left")

        log_frame = ttk.Frame(live_frame)
        log_frame.pack(side="left", fill="both", expand=True, padx=(8, 0))
        self.log_text = tk.Text(
            log_frame,
            height=7,
            width=44,
            wrap="word",
            font=("Consolas", 8),
            bg="#111827",
            fg="#d1fae5",
            insertbackground="#d1fae5",
            relief="flat",
            state="disabled",
        )
        scroll = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        help_text = (
            "1. Keep the Tampermonkey script v" + tf.SCRIPT_VERSION + " on in Taming.io and boxes ON (F2).\n"
            "2. Press Start, then click the Taming.io window during the countdown.\n"
            "3. The helper walks with W/A/S/D, waits until the reindeer is still, then taps Q. "
            "It pauses if Taming.io is not the active window.\n"
            "4. Press F8 or Stop to release all keys. Replay reads a saved .jsonl log without sending keys.\n"
            "5. To box more reindeer heads, copy a seen image hash from the log into HEAD_HASHES in the userscript."
        )
        ttk.Label(
            main,
            text=help_text,
            justify="left",
            wraplength=635,
            foreground="#444444",
        ).grid(row=4, column=0, sticky="w", pady=(8, 0))

        self.root.after(POLL_MS, self.poll)

    # -- logging -----------------------------------------------------------

    def _log(self, text: str) -> None:
        if not text:
            return
        try:
            self.log_text.configure(state="normal")
            self.log_text.insert("end", f"[{time.strftime('%H:%M:%S')}] {text}\n")
            lines = int(self.log_text.index("end-1c").split(".")[0])
            if lines > 300:
                self.log_text.delete("1.0", "40.0")
            self.log_text.configure(state="disabled")
            self.log_text.see("end")
        except Exception:
            pass

    # -- settings ----------------------------------------------------------

    def _read_settings(self) -> dict[str, Any]:
        try:
            port = int(self.port_var.get().strip())
        except ValueError:
            raise ValueError("Port must be a whole number, for example 8765.")
        if not 1 <= port <= 65535:
            raise ValueError("Port must be between 1 and 65535.")

        def read_float(name: str, raw: str, low: float, high: float) -> float:
            try:
                value = float(raw.strip())
            except ValueError:
                raise ValueError(f"{name} must be a number.")
            if not low <= value <= high:
                raise ValueError(f"{name} must be between {low:g} and {high:g}.")
            return value

        delay = read_float("Start delay", self.delay_var.get(), 0, 120)
        q_interval = read_float("Q interval", self.q_var.get(), 0.02, 10)
        deadzone = read_float("Deadzone", self.deadzone_var.get(), 0, 2000)
        tame_radius = read_float("Tame radius", self.tame_radius_var.get(), 0, 2000)
        still_time = read_float("Still time", self.still_time_var.get(), 0, 60)
        still_radius = read_float("Still radius", self.still_radius_var.get(), 0, 1000)
        stuck_time = read_float("Stuck time", self.stuck_time_var.get(), 0.2, 60)
        sidestep = read_float("Sidestep hold", self.sidestep_var.get(), 0.05, 10)
        lead = read_float("Lead time", self.lead_var.get(), 0, 2)
        patrol_after = read_float("Patrol after", self.patrol_after_var.get(), 0, 600)
        patrol_tap = read_float("Patrol tap", self.patrol_tap_var.get(), 0.05, 10)

        try:
            smooth_samples = int(self.smooth_var.get().strip())
        except ValueError:
            raise ValueError("Smooth samples must be a whole number, for example 3.")
        if not 1 <= smooth_samples <= 10:
            raise ValueError("Smooth samples must be between 1 and 10.")

        offset_parts = self.center_offset_var.get().split(",")
        if len(offset_parts) != 2:
            raise ValueError("Center offset must be two numbers like 0,0.")
        offset_x = read_float("Center offset X", offset_parts[0], -5000, 5000)
        offset_y = read_float("Center offset Y", offset_parts[1], -5000, 5000)

        spam_key = self.spam_var.get().strip()
        if not spam_key:
            raise ValueError("Spam key cannot be empty.")
        if len(spam_key) == 1:
            spam_key = spam_key.lower()

        return {
            "port": port,
            "delay": delay,
            "q_interval": q_interval,
            "deadzone": deadzone,
            "tame_radius": tame_radius,
            "stationary_seconds": still_time,
            "stationary_radius": still_radius,
            "stuck_seconds": stuck_time,
            "sidestep_hold": sidestep,
            "smooth_samples": smooth_samples,
            "lead_seconds": lead,
            "spam_key": spam_key,
            "center_offset_x": offset_x,
            "center_offset_y": offset_y,
            "patrol": bool(self.patrol_var.get()),
            "patrol_after_seconds": patrol_after,
            "patrol_tap_seconds": patrol_tap,
        }

    @staticmethod
    def _controller_kwargs(settings: dict[str, Any]) -> dict[str, Any]:
        keys = (
            "deadzone",
            "q_interval",
            "spam_key",
            "tame_radius",
            "stationary_seconds",
            "stationary_radius",
            "stuck_seconds",
            "sidestep_hold",
            "smooth_samples",
            "lead_seconds",
            "center_offset_x",
            "center_offset_y",
            "patrol",
            "patrol_after_seconds",
            "patrol_tap_seconds",
        )
        return {key: settings[key] for key in keys}

    # -- actions -----------------------------------------------------------

    def _prepare_new_worker(self) -> None:
        self._shown_error = False
        self._last_event_key = None
        self._seen_logged = set()
        self._version_warned = False
        self._last_warning = ""
        self._set_inputs_enabled(False)
        self.start_btn.config(state="disabled")
        self.replay_btn.config(state="disabled")
        self.stop_btn.config(state="normal")

    def on_start(self) -> None:
        if self.worker is not None:
            return
        try:
            settings = self._read_settings()
        except ValueError as exc:
            messagebox.showerror("Invalid setting", str(exc), parent=self.root)
            return
        worker = tf.TameWorker(
            port=settings["port"],
            delay=settings["delay"],
            focus_check=bool(self.focus_var.get()),
            record_path=(tf.RECORD_PATH if self.record_var.get() else None),
            **self._controller_kwargs(settings),
        )
        self._prepare_new_worker()
        self.worker = worker
        worker.start()
        self._show_state(worker.snapshot())

    def on_replay(self) -> None:
        if self.worker is not None:
            return
        try:
            settings = self._read_settings()
        except ValueError as exc:
            messagebox.showerror("Invalid setting", str(exc), parent=self.root)
            return
        start_dir = str(Path(tf.RECORD_PATH).parent)
        path = filedialog.askopenfilename(
            title="Choose a reindeer packet log",
            initialdir=start_dir,
            filetypes=[("JSON lines", "*.jsonl"), ("All files", "*.*")],
        )
        if not path:
            return
        worker = tf.ReplayWorker(
            replay_path=path,
            **self._controller_kwargs(settings),
        )
        self._prepare_new_worker()
        self.worker = worker
        worker.start()
        self._show_state(worker.snapshot())

    def on_stop(self) -> None:
        if self.worker is not None:
            self.worker.request_stop()
            self.stop_btn.config(state="disabled")
            self.status_label.config(text="Stopping...", fg="#555555")

    def on_close(self) -> None:
        if self.worker is not None and self.worker.is_alive():
            self.worker.request_stop()
            self.worker.join(timeout=2.0)
        self.root.destroy()

    def _set_inputs_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        for entry in self.inputs:
            entry.config(state=state)

    # -- display -----------------------------------------------------------

    def _draw_map(self, snap: dict[str, Any]) -> None:
        canvas = self.map_canvas
        canvas.delete("all")
        width = MAP_W
        height = MAP_H
        viewport = snap.get("viewport") or {}
        try:
            vw = float(viewport.get("width") or 0)
            vh = float(viewport.get("height") or 0)
        except (TypeError, ValueError):
            vw, vh = 0.0, 0.0
        if vw <= 0 or vh <= 0:
            canvas.create_text(
                width / 2,
                height / 2,
                text="No viewport data yet",
                fill="#9ca3af",
                font=("Segoe UI", 9),
            )
            return
        pad = 8
        scale = min((width - 2 * pad) / vw, (height - 2 * pad) / vh)
        map_w = vw * scale
        map_h = vh * scale
        left = pad
        top = pad
        canvas.create_rectangle(
            left, top, left + map_w, top + map_h, outline="#4b5563", fill="#1f2937"
        )
        for box in snap.get("boxes_data") or []:
            try:
                x = left + float(box["x"]) * scale
                y = top + float(box["y"]) * scale
                w = max(2.0, float(box["w"]) * scale)
                h = max(2.0, float(box["h"]) * scale)
                cx = left + float(box["cx"]) * scale
                cy = top + float(box["cy"]) * scale
            except (KeyError, TypeError, ValueError):
                continue
            canvas.create_rectangle(x, y, x + w, y + h, outline="#22c55e", width=2)
            canvas.create_oval(cx - 2, cy - 2, cx + 2, cy + 2, fill="#22c55e", outline="")

        center = snap.get("center")
        if isinstance(center, (list, tuple)) and len(center) == 2:
            try:
                ccx = left + float(center[0]) * scale
                ccy = top + float(center[1]) * scale
            except (TypeError, ValueError):
                ccx = left + map_w / 2
                ccy = top + map_h / 2
        else:
            ccx = left + map_w / 2
            ccy = top + map_h / 2
        canvas.create_line(ccx - 7, ccy, ccx + 7, ccy, fill="#22d3ee", width=1)
        canvas.create_line(ccx, ccy - 7, ccx, ccy + 7, fill="#22d3ee", width=1)
        canvas.create_oval(ccx - 4, ccy - 4, ccx + 4, ccy + 4, outline="#22d3ee")

    def _event_for(self, phase: str, status: str) -> tuple[str, str]:
        if phase == "countdown":
            return "countdown", "Countdown started - click the Taming.io window."
        if phase == "replay":
            if status.startswith("reindeer at"):
                return "replay-tracking", "Replay: tracking reindeer."
            if status.startswith("patrolling"):
                return "replay-patrol", "Replay: patrolling."
            if status.startswith("no reindeer"):
                return "replay-search", "Replay: no reindeer."
            return "replay", f"Replay: {status}"
        if phase == "running":
            if status.startswith("paused"):
                return "paused", "Paused: Taming.io window is not active. Keys released."
            if status.startswith("reindeer at"):
                return "tracking", f"Tracking reindeer: {status}"
            if status.startswith("patrolling"):
                return "patrol", f"Patrolling: {status}"
            if status.startswith("no reindeer"):
                return "searching", "Searching for a reindeer..."
            return "running", status
        if phase == "stopped":
            return "stopped", f"{status or 'Stopped'} - all keys released."
        return "starting", status or "Starting..."

    def _show_state(self, snap: dict[str, Any]) -> None:
        phase = str(snap.get("phase") or "stopped")
        status = str(snap.get("status") or "")
        port = snap.get("port")
        diag = snap.get("diagnostics") if isinstance(snap.get("diagnostics"), dict) else {}
        age = snap.get("packet_age")
        boxes = int(snap.get("boxes") or 0)
        diag_lines: list[str] = []

        self._draw_map(snap)

        # Event log on category change.
        event_key, event_text = self._event_for(phase, status)
        if event_key != self._last_event_key:
            self._last_event_key = event_key
            if event_text:
                self._log(event_text)

        # Warning and error text from the worker.
        warning = str(snap.get("warning") or "")
        if warning and warning != self._last_warning:
            self._last_warning = warning
            self._log(f"Warning: {warning}")

        # Discovery list and version check.
        if phase in ("running", "replay"):
            seen = diag.get("seen_images") if isinstance(diag, dict) else None
            if isinstance(seen, list):
                for item in seen:
                    if not isinstance(item, dict):
                        continue
                    hash_value = str(item.get("hash") or "")
                    if not hash_value or hash_value in self._seen_logged:
                        continue
                    self._seen_logged.add(hash_value)
                    self._log(
                        f"Seen image {hash_value} ({item.get('width', 0)}x{item.get('height', 0)}, "
                        f"{item.get('draws', 0)} draws) - add to HEAD_HASHES if it is a reindeer head."
                    )
            if phase == "running" and age is not None:
                version = str(snap.get("script_version") or "")
                if version != tf.SCRIPT_VERSION and not self._version_warned:
                    self._version_warned = True
                    self._log(
                        f"Userscript version {version or 'unknown'}; expected {tf.SCRIPT_VERSION}. "
                        "Copy the latest tamingio-reindeer-head.user.js into Tampermonkey."
                    )

        if phase == "countdown":
            self.status_label.config(text=status or "Starting...", fg="#1d4ed8")
            self.detail_label.config(
                text="Click the Taming.io browser window now so it receives the keys."
            )
            self.port_label.config(text=f"Local port {port}: listening on 127.0.0.1")
        elif phase == "replay":
            if status.startswith("reindeer at"):
                title = "Replay: tracking reindeer"
            elif status.startswith("patrolling"):
                title = "Replay: patrolling"
            elif status.startswith("no reindeer"):
                title = "Replay: no reindeer"
            else:
                title = status or "Replay"
            self.status_label.config(text=title, fg="#6d28d9")
            details = [status]
            if snap.get("progress") is not None:
                details.append(f"Replay progress: {float(snap['progress']) * 100:.0f}%")
            details.append(f"Simulated Q taps: {int(snap.get('q_taps') or 0)}")
            details.append("Replay only: no real keys are sent.")
            self.detail_label.config(text="\n".join(details))
            self.port_label.config(text="Local port: not used in replay mode", fg="#555555")
            diag_lines.append(f"Replay | saved userscript version {snap.get('script_version') or 'unknown'}")
        elif phase == "running":
            keys = str(snap.get("keys") or "")
            if status.startswith("paused"):
                self.status_label.config(text="Paused (Taming.io not active)", fg="#b45309")
                title = str(snap.get("focus_title") or "")
                lines = [
                    "Keys are released while another window is active.",
                    "Click the Taming.io browser window to resume.",
                ]
                if title:
                    lines.append(f"Active window: {title}")
                self.detail_label.config(text="\n".join(lines))
            elif status.startswith("reindeer at"):
                self.status_label.config(text="Tracking reindeer", fg="#15803d")
                detail = f"Boxes from browser: {boxes}"
                if age is not None:
                    detail += f" | last update {age:.2f} s ago"
                if keys:
                    detail += f" | holding {' + '.join(keys.upper())}"
                else:
                    detail += " | no movement keys"
                self.detail_label.config(text=status + "\n" + detail)
            elif status.startswith("patrolling"):
                self.status_label.config(text="Patrolling (no reindeer)", fg="#1d4ed8")
                self.detail_label.config(
                    text=status + "\nPatrol stops as soon as a reindeer appears."
                )
            else:
                self.status_label.config(text="Searching for a reindeer...", fg="#1d4ed8")
                if age is None:
                    detail = (
                        "Waiting for the Tampermonkey userscript. "
                        "Check that boxes are ON with F2 in Taming.io."
                    )
                elif age > 2.0:
                    detail = (
                        f"No new positions from the browser for {age:.1f} s. "
                        "Check that Taming.io is open and the userscript is running."
                    )
                else:
                    detail = (
                        f"No reindeer found. Boxes ON? Press F2 in Taming.io. "
                        f"Last update {age:.1f} s ago."
                    )
                self.detail_label.config(text=detail)
            if port:
                self.port_label.config(
                    text=f"Local port {port}: listening on 127.0.0.1", fg="#15803d"
                )
            else:
                self.port_label.config(text="Local port: not running", fg="#555555")
            parts = [f"Userscript v{snap.get('script_version') or 'unknown'}"]
            if age is None:
                parts.append("no packet yet")
            else:
                parts.append(f"packet age {age:.2f}s")
            parts.append(f"head draws {float(diag.get('head_draws_per_sec') or 0):.1f}/s")
            parts.append(f"total {int(float(diag.get('head_total_draws') or 0))}")
            parts.append(f"keys {keys.upper() if keys else 'none'}")
            diag_lines.append(" | ".join(parts))
            if diag.get("webgl"):
                diag_lines.append("WebGL is ON in Taming.io - turn it off in graphics settings.")
            seen = diag.get("seen_images")
            if isinstance(seen, list) and seen:
                top_items = []
                for item in seen[:3]:
                    if isinstance(item, dict):
                        top_items.append(
                            f"{str(item.get('hash', ''))[:10]}... "
                            f"{item.get('width', 0)}x{item.get('height', 0)} ({item.get('draws', 0)})"
                        )
                if top_items:
                    diag_lines.append("Seen img/h: " + ", ".join(top_items))
        else:
            self.status_label.config(text=status or "Stopped", fg="#555555")
            self.detail_label.config(
                text="Press Start. Then click the Taming.io window during the countdown."
            )
            if port:
                self.port_label.config(text=f"Local port {port}: not running", fg="#555555")
            else:
                self.port_label.config(text="Local port: not running", fg="#555555")

        self.diag_label.config(text="\n".join(diag_lines) if diag_lines else "No diagnostics yet.")

    def poll(self) -> None:
        if self.worker is not None:
            snap = self.worker.snapshot()
            self._show_state(snap)
            if not self.worker.is_alive():
                self.worker.join(timeout=0.2)
                self.worker = None
                self._set_inputs_enabled(True)
                self.start_btn.config(state="normal")
                self.replay_btn.config(state="normal")
                self.stop_btn.config(state="disabled")
                error = str(snap.get("error") or "")
                if error:
                    self._log(f"Error: {error}")
                    if not self._shown_error:
                        self._shown_error = True
                        messagebox.showerror("Helper error", error, parent=self.root)
        self.root.after(POLL_MS, self.poll)


def main() -> int:
    root = tk.Tk()
    TameUI(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
