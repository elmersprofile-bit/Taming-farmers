#!/usr/bin/env python3
"""Tkinter control window for the Taming.io reindeer helper.

Start it with run_tame.bat on Windows, or:
    python tame_ui.py
"""

from __future__ import annotations

import sys
from typing import Any, Optional

try:
    import tkinter as tk
    from tkinter import messagebox, ttk
except ImportError:
    raise SystemExit(
        "tkinter is missing. Use the normal python.org Windows Python, which includes tkinter."
    )

import tame_from_port as tf

POLL_MS = 100


class TameUI:
    def __init__(self, root: "tk.Tk") -> None:
        self.root = root
        root.title("Taming.io Reindeer Helper")
        root.minsize(540, 470)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.worker: Optional[tf.TameWorker] = None
        self._shown_error = False
        self.inputs: list[ttk.Entry] = []

        self.port_var = tk.StringVar(value="8765")
        self.delay_var = tk.StringVar(value="3")
        self.q_var = tk.StringVar(value="0.12")
        self.deadzone_var = tk.StringVar(value="35")
        self.spam_var = tk.StringVar(value="q")

        main = ttk.Frame(root, padding=12)
        main.grid(row=0, column=0, sticky="nsew")
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        main.columnconfigure(0, weight=1)

        # Status
        status_frame = ttk.LabelFrame(main, text="Status", padding=10)
        status_frame.grid(row=0, column=0, sticky="ew")
        status_frame.columnconfigure(0, weight=1)

        self.status_label = tk.Label(
            status_frame,
            text="Stopped",
            font=("Segoe UI", 13, "bold"),
            fg="#555555",
            anchor="w",
        )
        self.status_label.grid(row=0, column=0, sticky="w")

        self.detail_label = tk.Label(
            status_frame,
            text="Press Start. Then click the Taming.io window during the countdown.",
            justify="left",
            anchor="w",
            wraplength=490,
            font=("Segoe UI", 10),
        )
        self.detail_label.grid(row=1, column=0, sticky="w", pady=(5, 0))

        self.port_label = tk.Label(
            status_frame,
            text="Local port 8765: not running",
            justify="left",
            anchor="w",
            font=("Segoe UI", 10),
            fg="#555555",
        )
        self.port_label.grid(row=2, column=0, sticky="w", pady=(3, 0))

        # Settings
        settings = ttk.LabelFrame(main, text="Settings", padding=10)
        settings.grid(row=1, column=0, sticky="ew", pady=(10, 0))

        def add_entry(row: int, col: int, label: str, var: tk.StringVar, width: int = 8) -> None:
            ttk.Label(settings, text=label).grid(
                row=row, column=col, sticky="w", padx=(0, 4), pady=3
            )
            entry = ttk.Entry(settings, textvariable=var, width=width)
            entry.grid(row=row, column=col + 1, sticky="w", padx=(0, 20), pady=3)
            self.inputs.append(entry)

        add_entry(0, 0, "Port", self.port_var)
        add_entry(0, 2, "Start delay (s)", self.delay_var)
        add_entry(1, 0, "Q interval (s)", self.q_var)
        add_entry(1, 2, "Deadzone (px)", self.deadzone_var)
        add_entry(2, 0, "Q key", self.spam_var)
        ttk.Label(settings, text="Move keys: W A S D").grid(
            row=2, column=2, columnspan=2, sticky="w", pady=3
        )

        # Buttons
        buttons = ttk.Frame(main)
        buttons.grid(row=2, column=0, sticky="ew", pady=(12, 0))
        self.start_btn = ttk.Button(buttons, text="Start", command=self.on_start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(
            buttons, text="Stop (F8)", command=self.on_stop, state="disabled"
        )
        self.stop_btn.pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="Close", command=self.on_close).pack(side="right")

        # Help
        help_text = (
            "1. Keep the Tampermonkey script on in Taming.io and boxes ON (F2).\n"
            "2. Press Start, then click the Taming.io window during the countdown.\n"
            "3. The helper walks with W/A/S/D and taps Q while a reindeer is tracked.\n"
            "4. Press F8 or Stop to release all keys."
        )
        ttk.Label(
            main,
            text=help_text,
            justify="left",
            wraplength=500,
            foreground="#444444",
        ).grid(row=3, column=0, sticky="w", pady=(12, 0))

        self.root.after(POLL_MS, self.poll)

    # -- actions -----------------------------------------------------------

    def _read_settings(self) -> dict[str, Any]:
        try:
            port = int(self.port_var.get().strip())
        except ValueError:
            raise ValueError("Port must be a whole number, for example 8765.")
        if not 1 <= port <= 65535:
            raise ValueError("Port must be between 1 and 65535.")
        try:
            delay = float(self.delay_var.get().strip())
        except ValueError:
            raise ValueError("Start delay must be a number, for example 3.")
        if not 0 <= delay <= 120:
            raise ValueError("Start delay must be between 0 and 120 seconds.")
        try:
            q_interval = float(self.q_var.get().strip())
        except ValueError:
            raise ValueError("Q interval must be a number, for example 0.12.")
        if not 0.02 <= q_interval <= 10:
            raise ValueError("Q interval must be between 0.02 and 10 seconds.")
        try:
            deadzone = float(self.deadzone_var.get().strip())
        except ValueError:
            raise ValueError("Deadzone must be a number, for example 35.")
        if not 0 <= deadzone <= 2000:
            raise ValueError("Deadzone must be between 0 and 2000 pixels.")
        spam_key = self.spam_var.get().strip()
        if not spam_key:
            raise ValueError("Q key cannot be empty.")
        if len(spam_key) == 1:
            spam_key = spam_key.lower()
        return {
            "port": port,
            "delay": delay,
            "q_interval": q_interval,
            "deadzone": deadzone,
            "spam_key": spam_key,
        }

    def on_start(self) -> None:
        if self.worker is not None:
            return
        try:
            settings = self._read_settings()
        except ValueError as exc:
            messagebox.showerror("Invalid setting", str(exc), parent=self.root)
            return

        self._shown_error = False
        self.worker = tf.TameWorker(**settings)
        self.worker.start()
        self._set_inputs_enabled(False)
        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self._show_state(self.worker.snapshot())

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

    def _show_state(self, snap: dict[str, Any]) -> None:
        phase = snap.get("phase", "stopped")
        port = snap.get("port", self.port_var.get().strip())
        if phase == "countdown":
            self.status_label.config(text=snap.get("status", "Starting..."), fg="#1d4ed8")
            self.detail_label.config(
                text="Click the Taming.io browser window now so it receives the keys."
            )
            self.port_label.config(text=f"Local port {port}: listening on 127.0.0.1")
            return

        if phase == "running":
            status = str(snap.get("status", ""))
            boxes = int(snap.get("boxes") or 0)
            age = snap.get("packet_age")
            keys = str(snap.get("keys") or "")
            self.port_label.config(text=f"Local port {port}: listening on 127.0.0.1")
            if status.startswith("reindeer at"):
                self.status_label.config(text="Tracking reindeer", fg="#15803d")
                lines = [status]
                detail = f"Boxes from browser: {boxes}"
                if age is not None:
                    detail += f" | last update {age:.2f} s ago"
                if keys:
                    detail += f" | holding {' + '.join(keys.upper())}"
                else:
                    detail += " | in reach, no movement keys"
                lines.append(detail)
                self.detail_label.config(text="\n".join(lines))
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
                        f"No reindeer found. Boxes are ON? Press F2 in Taming.io. "
                        f"Last update {age:.1f} s ago."
                    )
                self.detail_label.config(text=detail)
            return

        # stopped / starting
        self.status_label.config(text=str(snap.get("status") or "Stopped"), fg="#555555")
        self.detail_label.config(
            text="Press Start. Then click the Taming.io window during the countdown."
        )
        self.port_label.config(text=f"Local port {port}: not running")

    def poll(self) -> None:
        if self.worker is not None:
            snap = self.worker.snapshot()
            self._show_state(snap)
            if not self.worker.is_alive():
                self.worker.join(timeout=0.2)
                self.worker = None
                self._set_inputs_enabled(True)
                self.start_btn.config(state="normal")
                self.stop_btn.config(state="disabled")
                error = str(snap.get("error") or "")
                if error and not self._shown_error:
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
