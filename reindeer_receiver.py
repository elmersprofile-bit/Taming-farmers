#!/usr/bin/env python3
"""Local receiver for reindeer head positions from the Tampermonkey userscript.

Run it directly to test:
    python reindeer_receiver.py

It listens on http://127.0.0.1:8765 (only this PC can connect):
    POST /reindeer   stores the JSON sent by the userscript
    GET  /reindeer   returns the newest stored JSON
    GET  /health     returns {"ok": true}

POST requests must send the header X-Reindeer-Token with the shared token.
Responses only allow the https://taming.io origin for browser CORS.

To use it from a later Python script in the same process:
    import reindeer_receiver
    reindeer_receiver.start_in_thread(8765)
    ...
    packet = reindeer_receiver.latest()
    if packet["boxes"]:
        target = packet["boxes"][0]   # x, y, w, h, cx, cy in viewport pixels

Coordinates are CSS pixels relative to the browser page viewport. The packet
also includes script_version, canvas bounds, and diagnostics (head draw
counts, WebGL state, seen img/h/ image hashes).
"""

from __future__ import annotations

import argparse
import copy
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
MAX_BODY_BYTES = 128 * 1024
BOX_KEYS = ("x", "y", "w", "h", "cx", "cy")
PROTOCOL_TOKEN = "tamingio-reindeer-helper-v2"
ALLOWED_ORIGIN = "https://taming.io"

_lock = threading.Lock()
_latest: dict[str, Any] = {
    "type": "reindeer",
    "script_version": "",
    "time": 0,
    "received": 0,
    "enabled": False,
    "viewport": {},
    "screen": {},
    "canvas": None,
    "diagnostics": {},
    "count": 0,
    "boxes": [],
}
_last_print_at = 0.0
_last_print_key = ""


def latest() -> dict[str, Any]:
    """Return a copy of the newest reindeer position packet."""
    with _lock:
        return copy.deepcopy(_latest)


def _clean_boxes(raw_boxes: Any) -> list[dict[str, float]]:
    if not isinstance(raw_boxes, list):
        return []
    boxes: list[dict[str, float]] = []
    for raw in raw_boxes[:64]:
        if not isinstance(raw, dict):
            continue
        try:
            boxes.append({key: round(float(raw[key]), 2) for key in BOX_KEYS})
        except (KeyError, TypeError, ValueError):
            continue
    return boxes


def _clean_dict(raw: Any) -> dict[str, Any]:
    return raw if isinstance(raw, dict) else {}


def _clean_seen_images(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    result: list[dict[str, Any]] = []
    for item in raw[:50]:
        if not isinstance(item, dict):
            continue
        hash_value = item.get("hash")
        if not isinstance(hash_value, str) or not hash_value:
            continue
        try:
            result.append(
                {
                    "hash": hash_value[:64],
                    "width": int(item.get("width") or 0),
                    "height": int(item.get("height") or 0),
                    "draws": int(item.get("draws") or 0),
                }
            )
        except (TypeError, ValueError):
            continue
    return result


def _clean_diagnostics(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    diagnostics: dict[str, Any] = {
        "webgl": bool(raw.get("webgl", False)),
        "seen_images": _clean_seen_images(raw.get("seen_images")),
    }
    for key in ("head_total_draws", "head_draws_per_sec"):
        try:
            diagnostics[key] = float(raw.get(key) or 0.0)
        except (TypeError, ValueError):
            diagnostics[key] = 0.0
    head_src = raw.get("head_src")
    diagnostics["head_src"] = head_src if isinstance(head_src, str) else ""
    return diagnostics


def _store(data: dict[str, Any]) -> dict[str, Any]:
    global _latest
    boxes = _clean_boxes(data.get("boxes"))
    script_version = data.get("script_version")
    packet = {
        "type": "reindeer",
        "script_version": script_version if isinstance(script_version, str) else "",
        "time": data.get("time", int(time.time() * 1000)),
        "received": int(time.time() * 1000),
        "enabled": bool(data.get("enabled", True)),
        "viewport": _clean_dict(data.get("viewport")),
        "screen": _clean_dict(data.get("screen")),
        "canvas": _clean_dict(data.get("canvas")) or None,
        "diagnostics": _clean_diagnostics(data.get("diagnostics")),
        "count": len(boxes),
        "boxes": boxes,
    }
    with _lock:
        _latest = packet
    return packet


def _print_update(packet: dict[str, Any]) -> None:
    """Print a short line, but do not flood the terminal at 10 updates per second."""
    global _last_print_at, _last_print_key
    now = time.monotonic()
    boxes = packet["boxes"]
    if boxes:
        first = boxes[0]
        key = f"{len(boxes)}:{round(first['cx'] / 4)}:{round(first['cy'] / 4)}"
        summary = (
            f"{len(boxes)} reindeer | first center=({first['cx']:.0f}, {first['cy']:.0f}) "
            f"size={first['w']:.0f}x{first['h']:.0f}"
        )
    else:
        key = "0"
        summary = "0 reindeer found"
    if key == _last_print_key and now - _last_print_at < 1.0:
        return
    _last_print_key = key
    _last_print_at = now
    print(f"[{time.strftime('%H:%M:%S')}] {summary}", flush=True)


class ReindeerHandler(BaseHTTPRequestHandler):
    server_version = "ReindeerReceiver/2.0"

    def _cors_origin(self) -> str | None:
        origin = self.headers.get("Origin")
        if origin == ALLOWED_ORIGIN:
            return ALLOWED_ORIGIN
        return None

    def _send_cors_headers(self) -> None:
        origin = self._cors_origin()
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Reindeer-Token")
            self.send_header("Access-Control-Allow-Private-Network", "true")

    def _send_json(self, status: int, data: dict[str, Any]) -> None:
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:  # noqa: N802
        origin = self._cors_origin()
        if origin is None:
            self.send_response(403)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/health":
            self._send_json(200, {"ok": True, "port": self.server.server_port})
        elif path == "/reindeer":
            self._send_json(200, latest())
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path != "/reindeer":
            self._send_json(404, {"error": "not found"})
            return
        token = self.headers.get("X-Reindeer-Token")
        if token != PROTOCOL_TOKEN:
            self._send_json(403, {"error": "bad token"})
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if length <= 0:
            self._send_json(400, {"error": "empty body"})
            return
        if length > MAX_BODY_BYTES:
            self._send_json(413, {"error": "body too large"})
            return
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"error": "invalid JSON"})
            return
        if not isinstance(data, dict):
            self._send_json(400, {"error": "JSON object expected"})
            return
        packet = _store(data)
        _print_update(packet)
        self._send_json(200, {"ok": True, "count": packet["count"]})

    def log_message(self, fmt: str, *args: Any) -> None:
        # Keep the terminal clean; updates are printed by _print_update.
        return


def make_server(port: int = DEFAULT_PORT, host: str = HOST) -> ThreadingHTTPServer:
    """Create the HTTP server without starting it."""
    server = ThreadingHTTPServer((host, port), ReindeerHandler)
    server.daemon_threads = True
    return server


def start_in_thread(port: int = DEFAULT_PORT, host: str = HOST) -> ThreadingHTTPServer:
    """Start the receiver in a background thread and return the server."""
    server = make_server(port, host)
    thread = threading.Thread(target=server.serve_forever, name="reindeer-receiver", daemon=True)
    thread.start()
    return server


def main() -> int:
    parser = argparse.ArgumentParser(description="Receive Taming.io reindeer positions on a local port.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Local port (default {DEFAULT_PORT}).")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    try:
        server = make_server(args.port)
    except OSError as exc:
        print(f"Could not listen on {HOST}:{args.port}: {exc}")
        print("Is the port already in use? Try another port or close the other program.")
        return 1
    print(f"Listening on http://{HOST}:{args.port}/reindeer", flush=True)
    print(f"Health check: http://{HOST}:{args.port}/health", flush=True)
    print("Keep this window open. Press Ctrl+C to stop.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
