#!/usr/bin/env python3
"""Walk to a tracked reindeer in Taming.io, wait for it to stay still, and spam Q.

Run this on the same Windows PC as the browser:
    python tame_from_port.py

It starts reindeer_receiver.py in this process (default port 8765), reads the
newest reindeer head box from the Tampermonkey userscript, and sends real
keyboard input:

- Holds W/A/S/D to keep the reindeer head near the calibrated player center.
- Uses a short smoothed/predicted target path, and taps sideways if stuck.
- Stops moving when the reindeer is near, waits for it to stay still, then
  taps the tame key (default Q).
- Pauses and releases keys unless the active window title contains "Taming".
- Releases all keys when the target is lost, the packet is stale, the boxes
  are off, focus is lost, or the script stops.
- Press F8 (or Ctrl+C) to stop.

The Tampermonkey userscript must be on. The UI (tame_ui.py / run_tame.bat)
adds live diagnostics, a map, logs, recording, and replay.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable, Optional

import reindeer_receiver

SCRIPT_VERSION = "0.2.0"
DEFAULT_PORT = 8765
DEFAULT_DELAY = 3.0
DEFAULT_DEADZONE = 35.0
DEFAULT_Q_INTERVAL = 0.12
DEFAULT_STALE_SECONDS = 1.5
DEFAULT_TAME_RADIUS = 70.0
DEFAULT_STATIONARY_SECONDS = 1.5
DEFAULT_STATIONARY_RADIUS = 12.0
DEFAULT_STUCK_SECONDS = 2.5
DEFAULT_SIDESTEP_HOLD = 0.30
DEFAULT_SMOOTH_SAMPLES = 3
DEFAULT_LEAD_SECONDS = 0.05
DEFAULT_PATROL_AFTER = 8.0
DEFAULT_PATROL_TAP = 0.45
MOVE_KEYS = ("w", "a", "s", "d")
RECORD_PATH = Path(__file__).resolve().with_name("reindeer_log.jsonl")


def _number(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _viewport_size(viewport: Any) -> tuple[float, float]:
    if not isinstance(viewport, dict):
        return 0.0, 0.0
    width = _number(viewport.get("width")) or 0.0
    height = _number(viewport.get("height")) or 0.0
    return width, height


def nearest_target(
    boxes: Any,
    viewport: Any,
    center: Optional[tuple[float, float]] = None,
) -> Optional[dict[str, float]]:
    """Return the valid box closest to the player center."""
    if not isinstance(boxes, list):
        return None
    if center is None:
        width, height = _viewport_size(viewport)
        if width <= 0 or height <= 0:
            return None
        center = (width / 2.0, height / 2.0)
    best: Optional[dict[str, float]] = None
    best_distance = float("inf")
    for raw in boxes:
        if not isinstance(raw, dict):
            continue
        cx = _number(raw.get("cx"))
        cy = _number(raw.get("cy"))
        if cx is None or cy is None:
            continue
        distance = (cx - center[0]) ** 2 + (cy - center[1]) ** 2
        if distance < best_distance:
            best_distance = distance
            best = {"cx": cx, "cy": cy}
    return best


def movement_for(
    target: dict[str, float],
    viewport: Any,
    deadzone: float,
    up: str = "w",
    left: str = "a",
    down: str = "s",
    right: str = "d",
    center: Optional[tuple[float, float]] = None,
) -> set[str]:
    """Choose held keys that move the player toward the target."""
    if center is None:
        width, height = _viewport_size(viewport)
        if width <= 0 or height <= 0:
            return set()
        center = (width / 2.0, height / 2.0)
    keys: set[str] = set()
    dx = target["cx"] - center[0]
    dy = target["cy"] - center[1]
    if dx < -deadzone:
        keys.add(left)
    elif dx > deadzone:
        keys.add(right)
    if dy < -deadzone:
        keys.add(up)
    elif dy > deadzone:
        keys.add(down)
    return keys


# ---------------------------------------------------------------------------
# Active window guard (Windows only; enabled on other systems fails open)
# ---------------------------------------------------------------------------

def _windows_foreground_title() -> str:
    try:
        import ctypes

        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(max(1, int(length) + 1))
        user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowTextW(hwnd, buf, len(buf))
        return buf.value
    except Exception:
        return ""


def _make_focus_probe() -> Optional[Callable[[], str]]:
    if sys.platform == "win32":
        return _windows_foreground_title
    return None


class FocusGuard:
    """Check that the active window belongs to Taming.io."""

    def __init__(
        self,
        enabled: bool = True,
        probe: Optional[Callable[[], str]] = None,
    ) -> None:
        self.enabled = bool(enabled)
        self.probe = probe if probe is not None else (_make_focus_probe() if self.enabled else None)
        self._last_at = float("-inf")
        self._title = ""
        self._active = True

    @property
    def supported(self) -> bool:
        return self.enabled and self.probe is not None

    def check(self, now_mono: float) -> tuple[bool, str]:
        if not self.enabled or self.probe is None:
            return True, self._title
        if now_mono - self._last_at >= 0.2:
            self._last_at = now_mono
            try:
                title = self.probe() or ""
            except Exception:
                title = ""
            self._title = title
            self._active = "taming" in title.lower()
        return self._active, self._title


# ---------------------------------------------------------------------------
# Keyboard output
# ---------------------------------------------------------------------------

class KeyboardOutput:
    """Send real key presses through pynput and remember held keys."""

    def __init__(self) -> None:
        try:
            from pynput.keyboard import Controller
        except Exception as exc:
            raise RuntimeError(
                "pynput is not available. Install it with 'pip install pynput', "
                "or run this script with the project .venv Python."
            ) from exc
        self._controller = Controller()
        self._held: set[str] = set()

    @property
    def held(self) -> set[str]:
        return set(self._held)

    def set_held(self, keys: set[str]) -> None:
        for key in sorted(self._held - keys):
            try:
                self._controller.release(key)
            except Exception:
                pass
            self._held.discard(key)
        for key in sorted(keys - self._held):
            try:
                self._controller.press(key)
                self._held.add(key)
            except Exception:
                pass

    def tap(self, key: str) -> None:
        self._controller.press(key)
        self._controller.release(key)

    def release_all(self) -> None:
        self.set_held(set())


class DryRunKeyboard:
    """Fake keyboard for replay: records keys but never sends real input."""

    def __init__(self) -> None:
        self._held: set[str] = set()
        self.taps: list[str] = []

    @property
    def held(self) -> set[str]:
        return set(self._held)

    def set_held(self, keys: set[str]) -> None:
        self._held = set(keys)

    def tap(self, key: str) -> None:
        if len(self.taps) < 100000:
            self.taps.append(key)

    def release_all(self) -> None:
        self._held.clear()


# ---------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------

class TameController:
    """Turn reindeer packets into WASD holds, Q taps, and patrol/stuck moves."""

    def __init__(
        self,
        keyboard: Any,
        *,
        deadzone: float = DEFAULT_DEADZONE,
        q_interval: float = DEFAULT_Q_INTERVAL,
        stale_seconds: float = DEFAULT_STALE_SECONDS,
        spam_key: str = "q",
        up: str = "w",
        left: str = "a",
        down: str = "s",
        right: str = "d",
        tame_radius: float = DEFAULT_TAME_RADIUS,
        stationary_seconds: float = DEFAULT_STATIONARY_SECONDS,
        stationary_radius: float = DEFAULT_STATIONARY_RADIUS,
        stuck_seconds: float = DEFAULT_STUCK_SECONDS,
        sidestep_hold: float = DEFAULT_SIDESTEP_HOLD,
        smooth_samples: int = DEFAULT_SMOOTH_SAMPLES,
        lead_seconds: float = DEFAULT_LEAD_SECONDS,
        center_offset_x: float = 0.0,
        center_offset_y: float = 0.0,
        patrol: bool = False,
        patrol_after_seconds: float = DEFAULT_PATROL_AFTER,
        patrol_tap_seconds: float = DEFAULT_PATROL_TAP,
        focus_enabled: bool = True,
        focus_probe: Optional[Callable[[], str]] = None,
    ) -> None:
        self.keyboard = keyboard
        self.deadzone = max(0.0, float(deadzone))
        self.q_interval = max(0.01, float(q_interval))
        self.stale_seconds = max(0.1, float(stale_seconds))
        self.spam_key = spam_key
        self.up = up
        self.left = left
        self.down = down
        self.right = right
        self.tame_radius = max(0.0, float(tame_radius))
        self.stationary_seconds = max(0.0, float(stationary_seconds))
        self.stationary_radius = max(0.0, float(stationary_radius))
        self.stuck_seconds = max(0.2, float(stuck_seconds))
        self.sidestep_hold = max(0.05, float(sidestep_hold))
        self.smooth_samples = max(1, int(smooth_samples))
        self.lead_seconds = max(0.0, float(lead_seconds))
        self.center_offset_x = float(center_offset_x)
        self.center_offset_y = float(center_offset_y)
        self.patrol = bool(patrol)
        self.patrol_after_seconds = max(0.0, float(patrol_after_seconds))
        self.patrol_tap_seconds = max(0.05, float(patrol_tap_seconds))
        self.focus_guard = FocusGuard(focus_enabled, focus_probe)

        self._last_q_at = float("-inf")
        self._samples: deque[tuple[float, float, float]] = deque(maxlen=self.smooth_samples)
        self._still_origin: Optional[tuple[float, float]] = None
        self._still_since = 0.0
        self._track_best: Optional[float] = None
        self._progress_at = 0.0
        self._sidestep_until = float("-inf")
        self._sidestep_key = ""
        self._sidestep_index = 0
        self._patrol_since: Optional[float] = None
        self.last_center: Optional[tuple[float, float]] = None
        self.last_focus_active = True
        self.last_focus_title = ""

    def _center_for(self, viewport: Any, canvas: Any) -> Optional[tuple[float, float]]:
        if isinstance(canvas, dict):
            left = _number(canvas.get("left"))
            top = _number(canvas.get("top"))
            width = _number(canvas.get("width"))
            height = _number(canvas.get("height"))
            if left is not None and top is not None and width and height and width > 0 and height > 0:
                return (
                    left + width / 2.0 + self.center_offset_x,
                    top + height / 2.0 + self.center_offset_y,
                )
        width, height = _viewport_size(viewport)
        if width > 0 and height > 0:
            return (
                width / 2.0 + self.center_offset_x,
                height / 2.0 + self.center_offset_y,
            )
        return None

    def _clear_target_state(self) -> None:
        self._samples.clear()
        self._still_origin = None
        self._still_since = 0.0
        self._track_best = None
        self._progress_at = 0.0
        self._sidestep_until = float("-inf")
        self._sidestep_key = ""

    def _smoothed_target(self) -> dict[str, float]:
        count = len(self._samples)
        if count == 1:
            cx, cy, _ = self._samples[0]
            return {"cx": cx, "cy": cy}
        sum_x = sum(sample[0] for sample in self._samples)
        sum_y = sum(sample[1] for sample in self._samples)
        cx = sum_x / count
        cy = sum_y / count
        if self.lead_seconds > 0 and count >= 2:
            x1, y1, t1 = self._samples[-2]
            x2, y2, t2 = self._samples[-1]
            dt = t2 - t1
            if dt > 1e-4:
                shift_x = max(-60.0, min(60.0, ((x2 - x1) / dt) * self.lead_seconds))
                shift_y = max(-60.0, min(60.0, ((y2 - y1) / dt) * self.lead_seconds))
                cx += shift_x
                cy += shift_y
        return {"cx": cx, "cy": cy}

    def update(self, packet: Optional[dict[str, Any]], now_wall: float, now_mono: float) -> str:
        """Apply one control step. Returns a short status label."""
        focus_active, focus_title = self.focus_guard.check(now_mono)
        self.last_focus_active = focus_active
        self.last_focus_title = focus_title
        if not focus_active:
            self.keyboard.set_held(set())
            self._clear_target_state()
            self._patrol_since = None
            return "paused: Taming.io window is not active"

        boxes: Any = []
        viewport: Any = {}
        canvas: Any = None
        fresh = False
        enabled_packet = False
        if isinstance(packet, dict):
            boxes = packet.get("boxes") or []
            viewport = packet.get("viewport") or {}
            canvas = packet.get("canvas") if isinstance(packet.get("canvas"), dict) else None
            received_ms = _number(packet.get("received")) or 0.0
            fresh = received_ms > 0 and (now_wall - received_ms / 1000.0) <= self.stale_seconds
            enabled_packet = bool(packet.get("enabled", True))

        center: Optional[tuple[float, float]] = None
        if fresh or (isinstance(packet, dict) and packet):
            center = self._center_for(viewport, canvas)
            if center is not None:
                self.last_center = center

        target_raw: Optional[dict[str, float]] = None
        if fresh and enabled_packet and boxes and center is not None:
            target_raw = nearest_target(boxes, viewport, center)

        if target_raw is None or center is None:
            self.keyboard.set_held(set())
            self._clear_target_state()
            if self.patrol and fresh and enabled_packet and self.last_center is not None:
                if self._patrol_since is None:
                    self._patrol_since = now_mono
                elapsed = now_mono - self._patrol_since
                if elapsed >= self.patrol_after_seconds:
                    directions = [self.up, self.right, self.down, self.left]
                    step = int((elapsed - self.patrol_after_seconds) / self.patrol_tap_seconds)
                    key = directions[step % len(directions)]
                    self.keyboard.set_held({key})
                    return f"patrolling (no reindeer); walking {key}"
                wait = max(0.0, self.patrol_after_seconds - elapsed)
                return f"no reindeer; keys released; patrol in {wait:.1f}s"
            self._patrol_since = None
            if isinstance(packet, dict) and packet.get("received") and not fresh:
                return "no reindeer; keys released (packet stale)"
            if isinstance(packet, dict) and packet.get("received") and not enabled_packet:
                return "no reindeer; keys released (boxes off)"
            return "no reindeer; keys released"

        self._patrol_since = None
        if self._samples:
            last_x, last_y, _ = self._samples[-1]
            if math.hypot(target_raw["cx"] - last_x, target_raw["cy"] - last_y) > 120.0:
                # A big jump means a new reindeer or a fresh lock. Do not blend
                # the old position into the new movement target.
                self._samples.clear()
        self._samples.append((target_raw["cx"], target_raw["cy"], now_mono))
        smooth = self._smoothed_target()
        keys = movement_for(
            smooth,
            viewport,
            self.deadzone,
            up=self.up,
            left=self.left,
            down=self.down,
            right=self.right,
            center=center,
        )

        dx = target_raw["cx"] - center[0]
        dy = target_raw["cy"] - center[1]
        distance = math.hypot(dx, dy)

        # Stuck detection: if walking keys are held but the target is not
        # getting closer, add a short sideways key to get around objects.
        sidestep_active = False
        if keys:
            if self._track_best is None or distance < self._track_best - 4.0:
                self._track_best = distance
                self._progress_at = now_mono
            if now_mono >= self._sidestep_until and now_mono - self._progress_at >= self.stuck_seconds:
                horizontal = (self.left in keys) or (self.right in keys)
                options = [self.up, self.down] if horizontal else [self.left, self.right]
                self._sidestep_key = options[self._sidestep_index % len(options)]
                self._sidestep_index += 1
                self._sidestep_until = now_mono + self.sidestep_hold
                self._progress_at = now_mono
                self._track_best = distance
            if now_mono < self._sidestep_until and self._sidestep_key:
                keys.add(self._sidestep_key)
                sidestep_active = True
        else:
            self._track_best = None
            self._progress_at = now_mono
            self._sidestep_until = float("-inf")
            self._sidestep_key = ""
        self.keyboard.set_held(keys)

        # Wait until the reindeer is near and stays still before tapping Q.
        in_reach = distance <= self.tame_radius
        if in_reach:
            if self._still_origin is None or math.hypot(
                target_raw["cx"] - self._still_origin[0],
                target_raw["cy"] - self._still_origin[1],
            ) > self.stationary_radius:
                self._still_origin = (target_raw["cx"], target_raw["cy"])
                self._still_since = now_mono
            still_for = now_mono - self._still_since
        else:
            self._still_origin = None
            self._still_since = now_mono
            still_for = 0.0

        pressed = False
        if in_reach and still_for >= self.stationary_seconds:
            if now_mono - self._last_q_at >= self.q_interval:
                self.keyboard.tap(self.spam_key)
                self._last_q_at = now_mono
            pressed = True

        coord = f"({target_raw['cx']:.0f}, {target_raw['cy']:.0f})"
        if keys:
            action = f"walking {''.join(sorted(keys))}"
            if sidestep_active:
                action += " (sidestep)"
        elif in_reach:
            action = "in reach"
        else:
            action = "stopping"
        if in_reach:
            if pressed:
                return f"reindeer at {coord}; {action}; still {still_for:.1f}s; pressing {self.spam_key}"
            return (
                f"reindeer at {coord}; {action}; waiting still "
                f"{still_for:.1f}/{self.stationary_seconds:.1f}s"
            )
        return f"reindeer at {coord}; {action}"


# ---------------------------------------------------------------------------
# Background workers
# ---------------------------------------------------------------------------

def _blank_state(port: Any) -> dict[str, Any]:
    return {
        "running": True,
        "phase": "starting",
        "status": "Starting...",
        "boxes": 0,
        "packet_age": None,
        "keys": "",
        "error": "",
        "port": port,
        "boxes_data": [],
        "viewport": {},
        "canvas": None,
        "center": None,
        "script_version": "",
        "diagnostics": {},
        "focus_active": True,
        "focus_title": "",
        "enabled": False,
        "warning": "",
        "recording": False,
        "progress": None,
        "q_taps": 0,
    }


def _packet_view(
    packet: Any,
    controller: TameController,
    keyboard: Any,
    age: Optional[float],
) -> dict[str, Any]:
    boxes = packet.get("boxes") if isinstance(packet, dict) else []
    boxes_data: list[dict[str, float]] = []
    if isinstance(boxes, list):
        for raw in boxes[:32]:
            if not isinstance(raw, dict):
                continue
            item = {key: _number(raw.get(key)) or 0.0 for key in ("x", "y", "w", "h", "cx", "cy")}
            boxes_data.append(item)
    diagnostics = {}
    if isinstance(packet, dict) and isinstance(packet.get("diagnostics"), dict):
        diagnostics = dict(packet["diagnostics"])
    viewport = {}
    if isinstance(packet, dict) and isinstance(packet.get("viewport"), dict):
        viewport = dict(packet["viewport"])
    canvas = None
    if isinstance(packet, dict) and isinstance(packet.get("canvas"), dict):
        canvas = dict(packet["canvas"])
    held = keyboard.held if hasattr(keyboard, "held") else set()
    return {
        "boxes_data": boxes_data,
        "viewport": viewport,
        "canvas": canvas,
        "center": controller.last_center,
        "script_version": str(packet.get("script_version") or "") if isinstance(packet, dict) else "",
        "diagnostics": diagnostics,
        "focus_active": bool(controller.last_focus_active),
        "focus_title": str(controller.last_focus_title or ""),
        "packet_age": age,
        "boxes": len(boxes_data),
        "keys": "".join(sorted(held)),
        "enabled": bool(packet.get("enabled", True)) if isinstance(packet, dict) else False,
    }


class TameWorker(threading.Thread):
    """Background receiver plus control loop used by the UI and CLI."""

    def __init__(
        self,
        *,
        port: int = DEFAULT_PORT,
        delay: float = DEFAULT_DELAY,
        deadzone: float = DEFAULT_DEADZONE,
        q_interval: float = DEFAULT_Q_INTERVAL,
        stale_seconds: float = DEFAULT_STALE_SECONDS,
        spam_key: str = "q",
        up: str = "w",
        left: str = "a",
        down: str = "s",
        right: str = "d",
        tame_radius: float = DEFAULT_TAME_RADIUS,
        stationary_seconds: float = DEFAULT_STATIONARY_SECONDS,
        stationary_radius: float = DEFAULT_STATIONARY_RADIUS,
        stuck_seconds: float = DEFAULT_STUCK_SECONDS,
        sidestep_hold: float = DEFAULT_SIDESTEP_HOLD,
        smooth_samples: int = DEFAULT_SMOOTH_SAMPLES,
        lead_seconds: float = DEFAULT_LEAD_SECONDS,
        center_offset_x: float = 0.0,
        center_offset_y: float = 0.0,
        patrol: bool = False,
        patrol_after_seconds: float = DEFAULT_PATROL_AFTER,
        patrol_tap_seconds: float = DEFAULT_PATROL_TAP,
        focus_check: bool = True,
        focus_probe: Optional[Callable[[], str]] = None,
        record_path: Optional[Any] = None,
        keyboard_factory: Any = None,
    ) -> None:
        super().__init__(daemon=True, name="tame-worker")
        self.port = int(port)
        self.delay = max(0.0, float(delay))
        self.deadzone = float(deadzone)
        self.q_interval = float(q_interval)
        self.stale_seconds = float(stale_seconds)
        self.spam_key = spam_key
        self.up = up
        self.left = left
        self.down = down
        self.right = right
        self.tame_radius = float(tame_radius)
        self.stationary_seconds = float(stationary_seconds)
        self.stationary_radius = float(stationary_radius)
        self.stuck_seconds = float(stuck_seconds)
        self.sidestep_hold = float(sidestep_hold)
        self.smooth_samples = int(smooth_samples)
        self.lead_seconds = float(lead_seconds)
        self.center_offset_x = float(center_offset_x)
        self.center_offset_y = float(center_offset_y)
        self.patrol = bool(patrol)
        self.patrol_after_seconds = float(patrol_after_seconds)
        self.patrol_tap_seconds = float(patrol_tap_seconds)
        self.focus_check = bool(focus_check)
        self.focus_probe = focus_probe
        self.record_path = str(record_path) if record_path else None
        self._keyboard_factory = keyboard_factory or KeyboardOutput
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.state: dict[str, Any] = _blank_state(self.port)
        self._warning = ""

    def request_stop(self) -> None:
        self.stop_event.set()

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            snap = dict(self.state)
            snap["boxes_data"] = [dict(box) for box in self.state.get("boxes_data", [])]
            snap["viewport"] = dict(self.state.get("viewport", {}))
            snap["diagnostics"] = dict(self.state.get("diagnostics", {}))
            return snap

    def _set(self, **fields: Any) -> None:
        with self.lock:
            self.state.update(fields)

    def run(self) -> None:
        server: Any = None
        keyboard: Any = None
        listener: Any = None
        record_file: Any = None
        try:
            try:
                server = reindeer_receiver.start_in_thread(self.port)
            except OSError as exc:
                self._set(
                    running=False,
                    phase="stopped",
                    status="Stopped",
                    error=(
                        f"Could not listen on 127.0.0.1:{self.port}: {exc}. "
                        "Close the other receiver or change the port."
                    ),
                )
                return
            try:
                keyboard = self._keyboard_factory()
            except RuntimeError as exc:
                self._set(running=False, phase="stopped", status="Stopped", error=str(exc))
                return
            listener = start_stop_listener(self.stop_event)
            controller = TameController(
                keyboard,
                deadzone=self.deadzone,
                q_interval=self.q_interval,
                stale_seconds=self.stale_seconds,
                spam_key=self.spam_key,
                up=self.up,
                left=self.left,
                down=self.down,
                right=self.right,
                tame_radius=self.tame_radius,
                stationary_seconds=self.stationary_seconds,
                stationary_radius=self.stationary_radius,
                stuck_seconds=self.stuck_seconds,
                sidestep_hold=self.sidestep_hold,
                smooth_samples=self.smooth_samples,
                lead_seconds=self.lead_seconds,
                center_offset_x=self.center_offset_x,
                center_offset_y=self.center_offset_y,
                patrol=self.patrol,
                patrol_after_seconds=self.patrol_after_seconds,
                patrol_tap_seconds=self.patrol_tap_seconds,
                focus_enabled=self.focus_check,
                focus_probe=self.focus_probe,
            )

            deadline = time.monotonic() + self.delay
            while not self.stop_event.is_set():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._set(
                    running=True,
                    phase="countdown",
                    status=f"Starting in {remaining:.1f}s - click the Taming.io window",
                    boxes=0,
                    boxes_data=[],
                    packet_age=None,
                    keys="",
                )
                self.stop_event.wait(0.05)
            if self.stop_event.is_set():
                self._set(running=False, phase="stopped", status="Stopped", keys="")
                return

            if self.record_path:
                try:
                    record_file = open(self.record_path, "w", encoding="utf-8", buffering=1)
                    self._set(recording=True)
                except OSError as exc:
                    self._warning = f"Could not write recording file: {exc}"
                    self._set(warning=self._warning)

            self._set(running=True, phase="running", status="Running. Searching for a reindeer...")
            last_received: Any = None
            started_at = time.monotonic()
            while not self.stop_event.is_set():
                packet = reindeer_receiver.latest()
                now_wall = time.time()
                mono_now = time.monotonic()
                status = controller.update(packet, now_wall, mono_now)
                received_ms = _number(packet.get("received")) if isinstance(packet, dict) else None
                age = max(0.0, now_wall - received_ms / 1000.0) if received_ms else None
                if record_file is not None and isinstance(packet, dict):
                    received = packet.get("received")
                    if received and received != last_received:
                        last_received = received
                        try:
                            record_file.write(
                                json.dumps({"t": round(mono_now - started_at, 4), "packet": packet}) + "\n"
                            )
                        except OSError as exc:
                            self._warning = f"Recording stopped: {exc}"
                            self._set(warning=self._warning)
                            try:
                                record_file.close()
                            except OSError:
                                pass
                            record_file = None
                view = _packet_view(packet, controller, keyboard, age)
                self._set(
                    running=True,
                    phase="running",
                    status=status,
                    warning=self._warning,
                    **view,
                )
                self.stop_event.wait(0.02)
            self._set(running=False, phase="stopped", status="Stopped", keys="")
        except Exception as exc:
            self._set(
                running=False,
                phase="stopped",
                status="Stopped",
                keys="",
                error=f"Stopped by error: {exc}",
            )
        finally:
            if record_file is not None:
                try:
                    record_file.close()
                except OSError:
                    pass
            if keyboard is not None:
                try:
                    keyboard.release_all()
                except Exception:
                    pass
            if listener is not None:
                try:
                    listener.stop()
                except Exception:
                    pass
            if server is not None:
                try:
                    server.shutdown()
                    server.server_close()
                except Exception:
                    pass
            self._set(running=False, phase="stopped", keys="", recording=False)


class ReplayWorker(threading.Thread):
    """Feed a recorded JSONL packet log through the controller without real keys."""

    def __init__(
        self,
        *,
        replay_path: str,
        deadzone: float = DEFAULT_DEADZONE,
        q_interval: float = DEFAULT_Q_INTERVAL,
        stale_seconds: float = DEFAULT_STALE_SECONDS,
        spam_key: str = "q",
        tame_radius: float = DEFAULT_TAME_RADIUS,
        stationary_seconds: float = DEFAULT_STATIONARY_SECONDS,
        stationary_radius: float = DEFAULT_STATIONARY_RADIUS,
        stuck_seconds: float = DEFAULT_STUCK_SECONDS,
        sidestep_hold: float = DEFAULT_SIDESTEP_HOLD,
        smooth_samples: int = DEFAULT_SMOOTH_SAMPLES,
        lead_seconds: float = DEFAULT_LEAD_SECONDS,
        center_offset_x: float = 0.0,
        center_offset_y: float = 0.0,
        patrol: bool = False,
        patrol_after_seconds: float = DEFAULT_PATROL_AFTER,
        patrol_tap_seconds: float = DEFAULT_PATROL_TAP,
        speed: float = 1.0,
    ) -> None:
        super().__init__(daemon=True, name="replay-worker")
        self.replay_path = str(replay_path)
        self.deadzone = float(deadzone)
        self.q_interval = float(q_interval)
        self.stale_seconds = float(stale_seconds)
        self.spam_key = spam_key
        self.tame_radius = float(tame_radius)
        self.stationary_seconds = float(stationary_seconds)
        self.stationary_radius = float(stationary_radius)
        self.stuck_seconds = float(stuck_seconds)
        self.sidestep_hold = float(sidestep_hold)
        self.smooth_samples = int(smooth_samples)
        self.lead_seconds = float(lead_seconds)
        self.center_offset_x = float(center_offset_x)
        self.center_offset_y = float(center_offset_y)
        self.patrol = bool(patrol)
        self.patrol_after_seconds = float(patrol_after_seconds)
        self.patrol_tap_seconds = float(patrol_tap_seconds)
        self.speed = max(0.05, float(speed))
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.state: dict[str, Any] = _blank_state(None)
        self.state.update(phase="replay", status="Loading replay file...")

    def request_stop(self) -> None:
        self.stop_event.set()

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            snap = dict(self.state)
            snap["boxes_data"] = [dict(box) for box in self.state.get("boxes_data", [])]
            snap["viewport"] = dict(self.state.get("viewport", {}))
            snap["diagnostics"] = dict(self.state.get("diagnostics", {}))
            return snap

    def _set(self, **fields: Any) -> None:
        with self.lock:
            self.state.update(fields)

    def run(self) -> None:
        keyboard = DryRunKeyboard()
        controller = TameController(
            keyboard,
            deadzone=self.deadzone,
            q_interval=self.q_interval,
            stale_seconds=self.stale_seconds,
            spam_key=self.spam_key,
            tame_radius=self.tame_radius,
            stationary_seconds=self.stationary_seconds,
            stationary_radius=self.stationary_radius,
            stuck_seconds=self.stuck_seconds,
            sidestep_hold=self.sidestep_hold,
            smooth_samples=self.smooth_samples,
            lead_seconds=self.lead_seconds,
            center_offset_x=self.center_offset_x,
            center_offset_y=self.center_offset_y,
            patrol=self.patrol,
            patrol_after_seconds=self.patrol_after_seconds,
            patrol_tap_seconds=self.patrol_tap_seconds,
            focus_enabled=False,
        )
        try:
            records: list[dict[str, Any]] = []
            with open(self.replay_path, "r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    item = json.loads(line)
                    if not isinstance(item, dict):
                        continue
                    t = _number(item.get("t"))
                    packet = item.get("packet")
                    if t is None or not isinstance(packet, dict):
                        continue
                    records.append({"t": t, "packet": packet})
            if not records:
                self._set(
                    running=False,
                    phase="stopped",
                    status="Replay failed",
                    error="The replay file has no packet records.",
                )
                return

            self._set(
                phase="replay",
                running=True,
                status=f"Replay started ({len(records)} packets, no keys sent)",
                progress=0.0,
                error="",
            )
            start_mono = time.monotonic()
            sim_start = records[0]["t"]
            for index, record in enumerate(records):
                if self.stop_event.is_set():
                    break
                target_elapsed = (record["t"] - sim_start) / self.speed
                while not self.stop_event.is_set():
                    wait = target_elapsed - (time.monotonic() - start_mono)
                    if wait <= 0:
                        break
                    self.stop_event.wait(min(0.05, wait))
                if self.stop_event.is_set():
                    break
                packet = record["packet"]
                received_ms = _number(packet.get("received")) or 0.0
                now_wall = received_ms / 1000.0 if received_ms else time.time()
                sim_mono = record["t"] - sim_start
                status = controller.update(packet, now_wall, sim_mono)
                view = _packet_view(packet, controller, keyboard, 0.0)
                self._set(
                    phase="replay",
                    running=True,
                    status=status,
                    progress=(index + 1) / len(records),
                    q_taps=len(keyboard.taps),
                    **view,
                )
            if self.stop_event.is_set():
                self._set(running=False, phase="stopped", status="Replay stopped", keys="")
            else:
                self._set(running=False, phase="stopped", status="Replay finished", keys="")
        except Exception as exc:
            self._set(
                running=False,
                phase="stopped",
                status="Replay failed",
                keys="",
                error=f"Replay error: {exc}",
            )
        finally:
            keyboard.release_all()
            self._set(running=False, phase="stopped", keys="")


def start_stop_listener(stop_event: threading.Event) -> Any:
    """Stop on F8. Returns the listener, or None if it cannot start."""
    try:
        from pynput import keyboard
    except Exception:
        return None

    def on_press(key: Any) -> Optional[bool]:
        if getattr(key, "name", None) == "f8":
            stop_event.set()
            return False
        return None

    try:
        listener = keyboard.Listener(on_press=on_press)
        listener.daemon = True
        listener.start()
        return listener
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Terminal version
# ---------------------------------------------------------------------------

def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Walk to a tracked Taming.io reindeer, wait until still, and spam Q."
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Local port (default {DEFAULT_PORT}).")
    parser.add_argument("--delay", type=float, default=DEFAULT_DELAY, help="Seconds to wait before sending keys.")
    parser.add_argument("--deadzone", type=float, default=DEFAULT_DEADZONE, help="Pixels around center where an axis stops.")
    parser.add_argument("--q-interval", type=float, default=DEFAULT_Q_INTERVAL, help="Seconds between Q taps.")
    parser.add_argument("--stale", type=float, default=DEFAULT_STALE_SECONDS, help="Ignore packets older than this many seconds.")
    parser.add_argument("--spam-key", default="q", help="Key to spam while a reindeer is still and in reach (default q).")
    parser.add_argument("--tame-radius", type=float, default=DEFAULT_TAME_RADIUS, help="Distance from center that counts as in reach.")
    parser.add_argument("--still-time", type=float, default=DEFAULT_STATIONARY_SECONDS, help="Seconds the reindeer must stay still before pressing Q.")
    parser.add_argument("--still-radius", type=float, default=DEFAULT_STATIONARY_RADIUS, help="Allowed movement before the still timer resets.")
    parser.add_argument("--stuck-time", type=float, default=DEFAULT_STUCK_SECONDS, help="Seconds without progress before a sidestep.")
    parser.add_argument("--sidestep", type=float, default=DEFAULT_SIDESTEP_HOLD, help="Seconds to hold a sidestep key.")
    parser.add_argument("--smooth-samples", type=int, default=DEFAULT_SMOOTH_SAMPLES, help="Number of box positions to average.")
    parser.add_argument("--lead", type=float, default=DEFAULT_LEAD_SECONDS, help="Seconds to lead a moving target.")
    parser.add_argument("--center-offset-x", type=float, default=0.0, help="Player center X offset in pixels.")
    parser.add_argument("--center-offset-y", type=float, default=0.0, help="Player center Y offset in pixels.")
    parser.add_argument("--patrol", action="store_true", help="Walk a small patrol pattern when no reindeer is found.")
    parser.add_argument("--patrol-after", type=float, default=DEFAULT_PATROL_AFTER, help="Seconds without a target before patrol starts.")
    parser.add_argument("--patrol-tap", type=float, default=DEFAULT_PATROL_TAP, help="Seconds per patrol direction.")
    parser.add_argument("--no-focus-check", dest="focus_check", action="store_false", default=True, help="Send keys even when Taming.io is not the active window.")
    parser.add_argument("--record", default=None, help="Save received packets to this JSONL file.")
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    if not 1 <= args.port <= 65535:
        print("--port must be between 1 and 65535")
        return 2
    if args.delay < 0:
        print("--delay must be 0 or more")
        return 2
    if args.smooth_samples < 1:
        print("--smooth-samples must be 1 or more")
        return 2

    worker = TameWorker(
        port=args.port,
        delay=args.delay,
        deadzone=args.deadzone,
        q_interval=args.q_interval,
        stale_seconds=args.stale,
        spam_key=args.spam_key,
        tame_radius=args.tame_radius,
        stationary_seconds=args.still_time,
        stationary_radius=args.still_radius,
        stuck_seconds=args.stuck_time,
        sidestep_hold=args.sidestep,
        smooth_samples=args.smooth_samples,
        lead_seconds=args.lead,
        center_offset_x=args.center_offset_x,
        center_offset_y=args.center_offset_y,
        patrol=args.patrol,
        patrol_after_seconds=args.patrol_after,
        patrol_tap_seconds=args.patrol_tap,
        focus_check=args.focus_check,
        record_path=args.record,
        keyboard_factory=KeyboardOutput,
    )
    print(f"Receiver: http://127.0.0.1:{args.port}/reindeer", flush=True)
    if args.delay > 0:
        print(
            f"Starting in {args.delay:g} seconds. Click the Taming.io browser window now. "
            "Press F8 to stop.",
            flush=True,
        )
    worker.start()
    last_status: Optional[str] = None
    try:
        while worker.is_alive():
            snap = worker.snapshot()
            if snap.get("phase") == "running":
                status = str(snap.get("status") or "")
                if status != last_status:
                    print(f"[{time.strftime('%H:%M:%S')}] {status}", flush=True)
                    last_status = status
            time.sleep(0.05)
        worker.join(1.0)
        snap = worker.snapshot()
        error = str(snap.get("error") or "")
        if error:
            print(error, flush=True)
            return 1
        print(f"Stopped: {snap.get('status') or 'Stopped'}. All keys released.", flush=True)
        return 0
    except KeyboardInterrupt:
        print("\nStopped: Ctrl+C pressed.", flush=True)
        worker.request_stop()
        worker.join(2.0)
        print("All keys released.", flush=True)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
