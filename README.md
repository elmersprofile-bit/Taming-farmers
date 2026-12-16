# Taming.io Reindeer Helper

A small helper for **Taming.io** on Windows. It draws boxes around reindeer heads, sends their positions to a local Python helper, walks to the reindeer with W/A/S/D, waits until it is still, then taps Q.

## Files

| File | What it does |
| --- | --- |
| `tamingio-reindeer-head.user.js` | Tampermonkey userscript. Boxes reindeer heads and sends positions and diagnostics to `127.0.0.1:8765`. |
| `reindeer_receiver.py` | Local HTTP receiver for the userscript packets. |
| `tame_from_port.py` | Walking and Q-spam logic. Used by the UI and the terminal version. |
| `tame_ui.py` | Control window with Start/Stop, live status, settings, map, log, recording, and replay. |
| `run_tame.bat` | One-click Windows launcher for the UI. |
| `requirements-tame.txt` | Package for the UI (`pynput`). |
| `delog.md` | Project log and change history. |

The older Python screen tracker (`bot.py`, `run_bot.bat`) is still in the repository but is not used by the userscript path.

## Quick start (Windows)

1. Install the **Tampermonkey** extension in your browser.
2. Install the userscript. Option A: after these files are merged into `main`, click this one-click link and choose Install in Tampermonkey:

   https://raw.githubusercontent.com/elmersprofile-bit/Taming-farmers/main/tamingio-reindeer-head.user.js

   Option B: open the Tampermonkey dashboard, create a new script, paste the contents of `tamingio-reindeer-head.user.js`, and save. Check that the version is `0.2.0`.
3. Open https://taming.io and start a game. Keep **Enable WebGL** off in the game graphics settings.
4. Double-click `run_tame.bat`. The first run creates `.venv-tame` and installs `pynput`, then opens **Taming.io Reindeer Helper**.
5. Keep boxes ON in Taming.io (press **F2** in the game if they are off).
6. Press **Start** in the window. During the 3-second countdown, click the Taming.io browser window.
7. Press **F8** or the **Stop (F8)** button to stop. All keys are released.

Do not run `reindeer_receiver.py` or `tame_from_port.py` at the same time as the UI, because the UI starts its own receiver on port 8765.

## What the helper does

- **Boxes all draws of the reindeer head image** `img/h/0dc6bb1893e2f75ce84d1080.png`. The overlay follows canvas scale, rotation, and flips.
- **Sends positions and diagnostics** to `http://127.0.0.1:8765/reindeer`. The packet contains the box center in page viewport pixels, the game canvas rectangle, userscript version, WebGL state, head draw rate, and seen `img/h/` image hashes.
- **Walks toward the nearest reindeer** with W/A/S/D, aiming at the game canvas center plus your center offset.
- **Smooths the target** by averaging recent box positions and leading a moving target by a small time.
- **Detects stuck movement** and adds a short sideways key to get around trees, rocks, and walls.
- **Waits for the reindeer to stay still** inside the tame radius for the still time before tapping Q.
- **Pauses when Taming.io is not the active window.** Active window title must contain "Taming". Keys are released while paused.
- **Optional patrol** walks a small square pattern after the patrol wait when no reindeer is found. It is off by default.
- **Records and replays packets.** Turn on "Record packets" to write `reindeer_log.jsonl`. Use **Replay...** to feed a saved log through the same logic with no real keys sent.
- **Token and origin checks.** POST requests need the `X-Reindeer-Token` header. Browser CORS responses only allow `https://taming.io`.
- **Version check.** The UI logs a warning if the userscript version does not match `0.2.0`.

## UI guide

- **Status:** current action, box count, last packet age, held keys, and local port state.
- **Diagnostics:** userscript version, packet age, head draws per second, WebGL warning, and top seen `img/h/` hashes.
- **Settings:** port, start delay, Q interval, deadzone, tame radius, still time, still radius, stuck time, sidestep hold, smooth samples, lead time, spam key, center offset X,Y, patrol wait, patrol tap.
- **Checkboxes:** pause when Taming.io is not active, patrol when no reindeer is found, record packets.
- **Live view:** a small map with the viewport, player center cross, and reindeer boxes, plus a selectable event log.
- **Buttons:** Start, Stop (F8), Replay..., Close.

### Adding more reindeer heads

The userscript only knows one head hash by default. While it runs, the UI log prints lines like:

```
Seen image <24-character hash> (352x319, 15 draws) - add to HEAD_HASHES if it is a reindeer head.
```

If a baby, adult, boss, or skin reindeer is not boxed, copy its hash from the log into the `HEAD_HASHES` list at the top of the userscript, then save it in Tampermonkey.

### Center offset

If the player is not at the exact center of the game canvas (for example after changing zoom or UI layout), set **Center offset X,Y** to small pixel values such as `0,0` or `5,-3`. The offset is added to the canvas center.

## Local port data format

Example packet:

```json
{
  "type": "reindeer",
  "script_version": "0.2.0",
  "time": 1234567890,
  "viewport": {"width": 1000, "height": 700},
  "screen": {"x": 0, "y": 0, "dpr": 1},
  "canvas": {"left": 0, "top": 0, "width": 1000, "height": 700},
  "enabled": true,
  "count": 1,
  "boxes": [{"x": 316.5, "y": 107.5, "w": 107, "h": 105, "cx": 370, "cy": 160}],
  "diagnostics": {
    "head_total_draws": 120,
    "head_draws_per_sec": 60,
    "head_src": "https://taming.io/img/h/0dc6bb1893e2f75ce84d1080.png",
    "webgl": false,
    "seen_images": [{"hash": "0dc6bb1893e2f75ce84d1080", "width": 352, "height": 319, "draws": 120}]
  }
}
```

The terminal version can also run directly:

```
python tame_from_port.py
python tame_from_port.py --help
```

## Troubleshooting

- **Badge says `WebGL is ON`:** turn off Enable WebGL in Taming.io graphics settings.
- **Badge says `port 8765: OFFLINE`:** start the helper first. Check the port number matches in the userscript and the UI.
- **Badge says `port 8765: BAD TOKEN` or UI logs old version:** replace the userscript with the latest file.
- **Keys do not reach the game:** click the Taming.io browser window. The helper pauses unless the active window title contains "Taming".
- **UI says Paused:** another window has focus. Click Taming.io.
- **No boxes:** press F2 in Taming.io. Check the diagnostics for head draws and seen hashes.
- **Window is not active but keys still press:** if the foreground title cannot be read, the focus check fails open. Use Stop (F8) if needed.

## Checks and limits

- Tested in a Linux VM: receiver endpoints, token check, packet cleaning, controller logic, stuck handling, stationary wait, patrol, focus pause, smoothing, record/replay, worker errors, and userscript behavior on a fake canvas2d page.
- Not tested: the real in-game Taming.io canvas, the tkinter window on Windows, `run_tame.bat` on Windows, and real key presses with `pynput`. Check these on your PC and report any issue.
