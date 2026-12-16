#!/usr/bin/env python3
"""Walk to a tracked reindeer in Taming.io and spam Q.

Run this on the same Windows PC as the browser:
    python tame_from_port.py

It starts reindeer_receiver.py in this process (default port 8765), reads the
newest reindeer head box from the Tampermonkey userscript, and sends real
keyboard input:

- Holds W/A/S/D to keep the reindeer head near the center of the viewport,
  which walks the player toward it.
- Taps Q at a steady rate while a reindeer is tracked.
- Releases all keys when the reindeer is lost, the packet goes stale, the
  boxes are turned off, or the script stops.
- Press F8 (or Ctrl+C) to stop. Keep the Taming.io browser window focused.

The Tampermonkey script must be on, and the box coordinates must be inside
the page viewport. The game usually fills the browser window, so aiming at
the viewport center aims at the player.

If you used run_bot.bat before, Python is in .venv:
    .venv\\Scripts\\python.exe tame_from_port.py
Otherwise install pynput once:
    pip install pynput
"""

from __future__ import annotations

import argparse
import math
import threading
import time
from typing import Any, Optional

import reindeer_receiver

DEFAULT_PORT = 8765
DEFAULT_DELAY = 3.0
DEFAULT_DEADZONE = 35.0
DEFAULT_Q_INTERVAL = 0.12
DEFAULT_STALE_SECONDS = 1.5
MOVE_KEYS = ("w", "a", "s", "d")


def _number(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def nearest_target(boxes: Any, viewport: Any) -> Optional[dict[str, float]]:
    """Return the valid box closest to the viewport center."""
    if not isinstance(boxes, list) or not isinstance(viewport, dict):
        return None
    width = _number(viewport.get("width"))
    height = _number(viewport.get("height"))
    if not width or not height or width <= 0 or height <= 0:
        return None
    center_x = width / 2.0
    center_y = height / 2.0
    best: Optional[dict[str, float]] = None
    best_distance = float("inf")
    for raw in boxes:
        if not isinstance(raw, dict):
            continue
        cx = _number(raw.get("cx"))
        cy = _number(raw.get("cy"))
        if cx is None or cy is None:
            continue
        distance = (cx - center_x) ** 2 + (cy - center_y) ** 2
        if distance < best_distance:
            best_distance = distance
            best = {"cx": cx, "cy": cy}
    return best


def movement_for(
    target: dict[str, float],
    viewport: dict[str, Any],
    deadzone: float,
    up: str = "w",
    left: str = "a",
    down: str = "s",
    right: str = "d",
) -> set[str]:
    """Choose held keys that move the player toward the target."""
    width = _number(viewport.get("width")) or 0.0
    height = _number(viewport.get("height")) or 0.0
    keys: set[str] = set()
    if width <= 0 or height <= 0:
        return keys
    dx = target["cx"] - width / 2.0
    dy = target["cy"] - height / 2.0
    if dx < -deadzone:
        keys.add(left)
    elif dx > deadzone:
        keys.add(right)
    if dy < -deadzone:
        keys.add(up)
    elif dy > deadzone:
        keys.add(down)
    return keys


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


class TameController:
    """Turn reindeer packets into WASD key holds and Q taps."""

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
        self._last_q_at = float("-inf")

    def update(self, packet: Optional[dict[str, Any]], now_wall: float, now_mono: float) -> str:
        """Apply one control step. Returns a short state label."""
        target: Optional[dict[str, float]] = None
        viewport: Any = {}
        if isinstance(packet, dict):
            boxes = packet.get("boxes") or []
            viewport = packet.get("viewport") or {}
            received_ms = _number(packet.get("received")) or 0.0
            fresh = (now_wall - received_ms / 1000.0) <= self.stale_seconds
            if packet.get("enabled", True) and fresh and boxes:
                target = nearest_target(boxes, viewport)
                if target is None:
                    viewport = {}

        if target is None:
            self.keyboard.set_held(set())
            return "no reindeer; keys released"

        keys = movement_for(
            target,
            viewport,
            self.deadzone,
            up=self.up,
            left=self.left,
            down=self.down,
            right=self.right,
        )
        self.keyboard.set_held(keys)
        if now_mono - self._last_q_at >= self.q_interval:
            self.keyboard.tap(self.spam_key)
            self._last_q_at = now_mono
        if keys:
            return f"reindeer at ({target['cx']:.0f}, {target['cy']:.0f}); walking {''.join(sorted(keys))}; tapping {self.spam_key}"
        return f"reindeer at ({target['cx']:.0f}, {target['cy']:.0f}); in reach; tapping {self.spam_key}"


class TameWorker(threading.Thread):
    """Background receiver plus control loop used by the tkinter UI."""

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
        self._keyboard_factory = keyboard_factory or KeyboardOutput
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.state: dict[str, Any] = {
            "running": True,
            "phase": "starting",
            "status": "Starting...",
            "boxes": 0,
            "packet_age": None,
            "keys": "",
            "error": "",
            "port": self.port,
        }

    def request_stop(self) -> None:
        self.stop_event.set()

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return dict(self.state)

    def _set(self, **fields: Any) -> None:
        with self.lock:
            self.state.update(fields)

    def run(self) -> None:
        server: Any = None
        keyboard: Any = None
        listener: Any = None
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
                    packet_age=None,
                    keys="",
                )
                self.stop_event.wait(0.05)
            if self.stop_event.is_set():
                self._set(running=False, phase="stopped", status="Stopped", keys="")
                return

            self._set(running=True, phase="running", status="Running. Searching for a reindeer...")
            while not self.stop_event.is_set():
                packet = reindeer_receiver.latest()
                now_wall = time.time()
                status = controller.update(packet, now_wall, time.monotonic())
                boxes = packet.get("boxes") if isinstance(packet, dict) else []
                received_ms = _number(packet.get("received")) if isinstance(packet, dict) else None
                age = max(0.0, now_wall - received_ms / 1000.0) if received_ms else None
                held = keyboard.held if hasattr(keyboard, "held") else set()
                self._set(
                    running=True,
                    phase="running",
                    status=status,
                    keys="".join(sorted(held)),
                    boxes=len(boxes) if isinstance(boxes, list) else 0,
                    packet_age=age,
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


def countdown(seconds: float, stop_event: threading.Event) -> bool:
    """Wait before sending keys. Returns False if stopped early."""
    if seconds > 0:
        print(
            f"Starting in {seconds:g} seconds. Click the Taming.io browser window now. "
            "Press F8 to stop.",
            flush=True,
        )
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if stop_event.wait(0.1):
                return False
    return not stop_event.is_set()


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Walk to a tracked Taming.io reindeer with WASD and spam Q."
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Local port (default {DEFAULT_PORT}).")
    parser.add_argument("--delay", type=float, default=DEFAULT_DELAY, help="Seconds to wait before sending keys.")
    parser.add_argument("--deadzone", type=float, default=DEFAULT_DEADZONE, help="Pixels around center where an axis stops.")
    parser.add_argument("--q-interval", type=float, default=DEFAULT_Q_INTERVAL, help="Seconds between Q taps.")
    parser.add_argument("--stale", type=float, default=DEFAULT_STALE_SECONDS, help="Ignore packets older than this many seconds.")
    parser.add_argument("--spam-key", default="q", help="Key to spam while a reindeer is tracked (default q).")
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    if not 1 <= args.port <= 65535:
        print("--port must be between 1 and 65535")
        return 2
    if args.delay < 0:
        print("--delay must be 0 or more")
        return 2

    try:
        server = reindeer_receiver.start_in_thread(args.port)
    except OSError as exc:
        print(f"Could not listen on 127.0.0.1:{args.port}: {exc}")
        print("Close the other receiver on this port, or use --port with the same LOCAL_PORT in the userscript.")
        return 1

    stop_event = threading.Event()
    listener = None
    keyboard_output: Optional[KeyboardOutput] = None
    try:
        try:
            keyboard_output = KeyboardOutput()
        except RuntimeError as exc:
            print(exc)
            return 1
        listener = start_stop_listener(stop_event)
        print(f"Receiver: http://127.0.0.1:{args.port}/reindeer", flush=True)
        print("Waiting for the Tampermonkey userscript to send reindeer positions.", flush=True)
        if listener is None:
            print("Note: F8 stop key is not available. Use Ctrl+C to stop.", flush=True)

        if not countdown(args.delay, stop_event):
            print("Stopped before sending any keys.", flush=True)
            return 0

        controller = TameController(
            keyboard_output,
            deadzone=args.deadzone,
            q_interval=args.q_interval,
            stale_seconds=args.stale,
            spam_key=args.spam_key,
        )
        last_status = None
        print("Running. Press F8 or Ctrl+C to stop.", flush=True)
        while not stop_event.is_set():
            packet = reindeer_receiver.latest()
            status = controller.update(packet, time.time(), time.monotonic())
            if status != last_status:
                print(f"[{time.strftime('%H:%M:%S')}] {status}", flush=True)
                last_status = status
            stop_event.wait(0.02)
        print("Stopped: F8 pressed.", flush=True)
        return 0
    except KeyboardInterrupt:
        print("\nStopped: Ctrl+C pressed.", flush=True)
        return 0
    except Exception as exc:
        print(f"\nStopped by error: {exc}", flush=True)
        return 1
    finally:
        # Release movement and Q first, then stop the listener and server.
        if keyboard_output is not None:
            keyboard_output.release_all()
        if listener is not None:
            try:
                listener.stop()
            except Exception:
                pass
        try:
            server.shutdown()
            server.server_close()
        except Exception:
            pass
        print("All keys released.", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
