# Project Log: Taming.io Reindeer Helper

## What this project is

A helper project for **Taming.io**. There are two versions:

- **Tampermonkey userscript (current):** runs in the browser and draws a box around reindeer heads. It hooks the game canvas and watches for the in-game reindeer head image (`img/h/0dc6bb1893e2f75ce84d1080.png`). It finds the exact draw position, so it does not guess colors.
- **Python bot (earlier):** captures the screen and looks for a red nose and brown fur. It can walk toward a reindeer and press the tame key. The live game did not detect well with this method, so the userscript is now the first step.

The Python bot uses only OpenCV, NumPy, mss, and pynput. It does not use neural networks or a trained model.

## Files

| File | Purpose |
| --- | --- |
| `tamingio-reindeer-head.user.js` | Tampermonkey userscript (v0.2.0). Draws boxes over all draws of reindeer head images, sends positions plus canvas rect and diagnostics to a local port, and lists seen `img/h/` image hashes. F2 or a click on the badge turns boxes on or off. |
| `reindeer_receiver.py` | Small local HTTP server on `127.0.0.1:8765`. Checks the `X-Reindeer-Token` header, allows CORS only for `https://taming.io`, and stores the newest packet including canvas rect, version, and diagnostics. |
| `tame_from_port.py` | Python control script with `TameController`, `FocusGuard`, `TameWorker`, and `ReplayWorker`. Walks toward a smoothed/led target, sidesteps when stuck, waits for the reindeer to stay still before Q, pauses when Taming.io is not active, can patrol, can record and replay packets, and releases all keys on stop. F8 or Ctrl+C stops it. |
| `tame_ui.py` | Tkinter control window: Start, Stop, Replay, Close, live status, diagnostics, all settings, checkboxes for focus guard/patrol/record, mini-map, and event log. |
| `README.md` | One-page setup and usage guide with userscript install link, features, UI guide, packet example, and troubleshooting. |
| `run_tame.bat` | Windows launcher for `tame_ui.py`. Creates `.venv-tame`, installs `pynput`, and opens the UI. |
| `requirements-tame.txt` | Packages for the UI launcher (`pynput` only). |
| `bot.py` | Python bot: capture, detection, tracker, state machine, input control, F8 stop key, debug preview, game overlay. |
| `config.json` | User settings: capture area, FPS, colors, movement keys, tame key, timing, overlay. |
| `run_bot.bat` | One-click Windows launcher. It creates a local `.venv`, installs packages, starts `bot.py`, and pauses on errors. |
| `requirements.txt` | Packages for normal runs (`opencv-python-headless`). |
| `requirements-debug.txt` | Packages for `--debug` runs (`opencv-python` with window support). |
| `.gitignore` | Ignores `.venv/`, `.venv-debug/`, `.venv-tame/`, Python cache files, and `reindeer_log*.jsonl` recordings. |
| `delog.md` | This project log. |

## How to install the userscript

1. Install the Tampermonkey browser extension.
2. Install `tamingio-reindeer-head.user.js` v0.2.0. Either open this one-click link after the branch is merged into `main`:

   https://raw.githubusercontent.com/elmersprofile-bit/Taming-farmers/main/tamingio-reindeer-head.user.js

   Or open the Tampermonkey dashboard, choose **Create a new script**, paste the contents of `tamingio-reindeer-head.user.js`, and save it.
3. Open https://taming.io and start a game. Use the normal canvas renderer: turn **Enable WebGL** off in the game graphics settings.
4. When a reindeer is on screen, a green box and the word `REINDEER` appear around its head. Every draw of the head image is boxed.
5. Press **F2** or click the badge at the top left to toggle the boxes.

The badge shows how many heads are found and the local port state (`OK`, `BAD TOKEN`, `OFFLINE`). If it says `WebGL is ON`, turn off Enable WebGL in Taming.io so the userscript can see the canvas draws.

If baby, adult, boss, or skin reindeer use other head images, run the helper and look at the event log in the UI. It lists seen `img/h/` hashes such as `Seen image <hash> (width x height, draws)`. Copy the correct hash into `HEAD_HASHES` at the top of the script, then save it in Tampermonkey.

## Sending positions to Python (local port)

The userscript sends JSON to `http://127.0.0.1:8765/reindeer` with Tampermonkey's `GM_xmlhttpRequest`. This avoids browser cross-origin and local-network blocks. The script declares `@connect 127.0.0.1` and `@connect localhost` in its header. If Tampermonkey asks to allow the connection, choose allow. The POST includes the header `X-Reindeer-Token: tamingio-reindeer-helper-v2`. The receiver rejects requests without this exact token (HTTP 403), accepts bodies up to 128 KiB, and sends CORS headers only for `Origin: https://taming.io`.

1. Run the receiver:
   ```
   python reindeer_receiver.py
   ```
   Use `--port` to pick another port. Then set the same `LOCAL_PORT` at the top of the userscript.
2. Open Taming.io with the userscript on. The badge shows `port 8765: OK` when the receiver answers, or `OFFLINE` when it does not.
3. The receiver prints a short line when it gets data. Check the newest packet with `http://127.0.0.1:8765/reindeer`.

The userscript sends on change (up to 10 times per second) and sends the same state again every 0.5 s. It also sends an empty list when boxes are off or no reindeer is found.

Packet example:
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
  "boxes": [
    {"x": 316.5, "y": 107.5, "w": 107, "h": 105, "cx": 370, "cy": 160}
  ],
  "diagnostics": {
    "head_total_draws": 120,
    "head_draws_per_sec": 60,
    "head_src": "https://taming.io/img/h/0dc6bb1893e2f75ce84d1080.png",
    "webgl": false,
    "seen_images": [{"hash": "0dc6bb1893e2f75ce84d1080", "width": 352, "height": 319, "draws": 120}]
  }
}
```

Box values are CSS pixels in the browser page viewport. `cx` and `cy` are the box center. `x`, `y` are the top-left corner. `screen.x` and `screen.y` are the browser window position, and `dpr` is the device pixel ratio. `canvas` is the game canvas rectangle in viewport CSS pixels. `diagnostics` holds head draw counts and rate, WebGL status, and the top 25 seen `img/h/` images with hash, size, and draw count.

Use it from a later Python script in the same process:
```python
import reindeer_receiver

reindeer_receiver.start_in_thread(8765)
# ... later in your loop ...
packet = reindeer_receiver.latest()
if packet["boxes"]:
    target = packet["boxes"][0]  # use target["cx"], target["cy"]
```

Or run `reindeer_receiver.py` in one terminal and read it from another process:
```python
import json, urllib.request
packet = json.load(urllib.request.urlopen("http://127.0.0.1:8765/reindeer"))
```

The receiver only listens on `127.0.0.1`, so other PCs on your network cannot connect to it.

## UI launcher (run_tame.bat)

Double-click `run_tame.bat` on Windows. The first run creates `.venv-tame` and installs `pynput`. Then the **Taming.io Reindeer Helper** window opens.

1. Keep the Tampermonkey userscript v0.2.0 on in Taming.io and boxes ON (F2).
2. Check the settings in the window. Defaults: Port `8765`, Start delay `3`, Q interval `0.12`, Deadzone `35`, Tame radius `70`, Still time `1.5`, Still radius `12`, Stuck time `2.5`, Sidestep hold `0.30`, Smooth samples `3`, Lead time `0.05`, Spam key `q`, Center offset X,Y `0,0`, Patrol after `8`, Patrol tap `0.45`.
3. Checkboxes: pause when Taming.io is not the active window (on by default), patrol when no reindeer is found (off by default), record packets to `reindeer_log.jsonl` (off by default).
4. Press **Start**. During the countdown, click the Taming.io browser window so it receives the keys.
5. The window shows status (`Tracking reindeer`, `Patrolling`, `Paused`, or `Searching for a reindeer...`), box count, packet age, held keys, local port state, and diagnostics (userscript version, packet age, head draws per second, total head draws, WebGL warning, top seen `img/h/` hashes). A mini-map shows the viewport, player center cross, and reindeer boxes. The event log shows status changes, seen image hashes, warnings, and a userscript version mismatch warning.
6. **Replay...** loads a saved `.jsonl` log and runs it through the same controller with fake keys only (no real keys). The status shows replay progress and simulated Q taps.
7. Press **Stop (F8)** in the window or **F8** on the keyboard to stop. All keys are released. **Close** exits the window and stops the helper.

If the port is busy or `pynput` is missing, a message box shows the error. The UI starts its own receiver, so do not run `reindeer_receiver.py` or `tame_from_port.py` at the same time. The helper pauses and releases keys whenever the active window title does not contain "Taming". If the foreground title cannot be read, the focus check fails open.

## Auto-walk and Q spam script

`tame_from_port.py` uses the positions from the local port to control Taming.io from outside the browser. The terminal version still works if you prefer it over the UI.

1. Keep the Tampermonkey userscript on in Taming.io.
2. Stop any separate `reindeer_receiver.py` window, because the control script starts its own receiver on port 8765.
3. Run one of these in a terminal:
   ```
   python tame_from_port.py
   ```
   If you used `run_bot.bat` before, use the project environment:
   ```
   .venv\Scripts\python.exe tame_from_port.py
   ```
   If `pynput` is missing, run `pip install pynput`.
4. During the 3-second countdown, click the Taming.io browser window so it has keyboard focus.
5. When the userscript sends a reindeer box, the script holds the W/A/S/D keys that move the player toward the smoothed and led target. When the box is inside `tame_radius`, it stops moving and waits until the reindeer stays within `still_radius` for `still_seconds`, then taps Q every `q_interval`. If walking keys are held but the distance does not improve for `stuck_seconds`, it adds a short sideways key for `sidestep` seconds.
6. The player center is the center of the `canvas` rectangle plus the center offset, with the page viewport center as fallback. Use the offset if the player is not at the exact canvas center.
7. With `--patrol`, an empty fresh packet starts a square W/A/S/D patrol after `--patrol-after` seconds, changing direction every `--patrol-tap` seconds. Patrol is off by default and stops the moment a reindeer appears. It does not run on stale or boxes-off packets.
8. The script pauses and releases keys when the active window title does not contain "Taming" on Windows. Use `--no-focus-check` to disable that check. On non-Windows systems the focus check fails open.
9. Use `--record reindeer_log.jsonl` to save received packets, or check the box in the UI. The UI Replay button reads that log and sends no real keys.
10. Press **F8** or Ctrl+C to stop. The script releases all keys when stopped, when no reindeer is found, when boxes are off, when paused, or when the packet is older than 1.5 s.

Use these options to tune it (the UI exposes the same values):
- `--deadzone 35`: pixels from center where an axis stops moving.
- `--tame-radius 70`, `--still-time 1.5`, `--still-radius 12`: reach and stationary wait before Q.
- `--q-interval 0.12`: seconds between Q taps. `--spam-key q`: key to spam.
- `--stuck-time 2.5`, `--sidestep 0.30`: stuck detection and sidestep hold.
- `--smooth-samples 3`, `--lead 0.05`: target smoothing and prediction.
- `--center-offset-x 0`, `--center-offset-y 0`: player center offset in pixels.
- `--patrol`, `--patrol-after 8`, `--patrol-tap 0.45`: optional patrol when no reindeer is found.
- `--no-focus-check`: send keys even when the active window title does not contain "Taming".
- `--delay 3`: seconds before sending keys. `--stale 1.5`: ignore older packets. `--port 8765`: must match `LOCAL_PORT` in the userscript.
- `--record PATH`: save packets as JSON lines for replay.

## How to run the Python bot

1. Install Python 3.9 or newer from python.org. Enable "Add python.exe to PATH".
2. Double-click `run_bot.bat`.
3. Wait for setup. The first run creates `.venv` and installs packages.
4. Focus the Taming.io browser window during the 3-second countdown.
5. Press **F8** at any time to release all keys and stop.

For a live preview with color sliders, run `run_bot.bat --debug`. It uses a separate `.venv-debug` because a visible OpenCV window needs the GUI build.

## How it works

### 1. Capture

- `mss` grabs the configured monitor or region.
- The frame is resized to the work size (`scale`, default 0.5) and converted to HSV.
- Default capture is the full primary monitor. For correct steering, set `capture.region` to the game area so the middle of the capture is the middle of the game view.

### 2. Finder (red nose and brown fur)

A target must pass all of these checks in the downscaled frame:

- Bright red nose pixels (`H` 0-10 and 170-180, high saturation and value).
- Area between `min_contour_area` and `max_contour_area` (6-260 by default).
- Bounding-box aspect ratio between 0.65 and 1.55.
- Shape is compact (`min_fill_ratio`) and solid (`min_red_solidity`). Rings and thin lines fail.
- Enough brown fur pixels around the nose (`brown_s_min`, `min_brown_pixels`, `min_brown_ratio`).
- Fur touches the nose border (`min_fur_contact_ratio`).
- Fur sits above the nose too (`min_top_fur_ratio`). This rejects apples with brown only below them.
- The red pixels are not inside an `ignore_rects` box. Use these to mask HUD or fixed UI.

The nearest valid target to the reference point wins, with a small bonus for more fur.

### 3. Lock and confirmation

- A full-scan target must appear at nearly the same spot for `confirm_frames` frames in a row (default 3) within `confirm_radius_px`. This stops random red things from locking the bot.
- After lock, the tracker searches a 300x300 work-pixel ROI around the last position.
- After `lost_frames_before_full_scan` missed frames (default 8), the lock is dropped and the bot returns to full scan. Reacquiring also needs frame confirmation.

### 4. State machine

- **PATROL**: taps W/A/S/D with random human-like timing while scanning.
- **APPROACH**: holds the keys that steer toward the target until it is within `tame_range_px`.
- **Verify**: inside tame range, releases keys and waits 1.5-2 seconds. The timer restarts if the target moves more than `stationary_radius_px`.
- **TAME**: presses the tame key (default `e`) or clicks the mouse, waits, then returns to PATROL.
- **RECOVER**: releases all keys when the lock is lost, pauses, then returns to PATROL.

### 5. Safe input

- Movement keys and the tame key are set in `config.json`.
- Keys are always released on a missed frame, a state change, F8, or exit.
- The F8 listener releases all keys before it signals the main loop to stop.
- The input controller blocks all later key presses after an emergency stop.

### 6. Game overlay

- On Windows, a topmost click-through overlay draws over the captured game area.
- It shows the target box, a line from the center, the center marker, and a status label such as `APPROACH | ROI LOCK | F8 = STOP`.
- While checking a new candidate it shows `CHECKING 1/3` and a white box.
- It uses tkinter, which comes with normal Windows Python. No extra package is needed.
- It only draws green, cyan, gray, white, and black, so the bot cannot see its own drawing as a red nose or brown fur.
- Turn it off or show the tracking ROI box in the `overlay` section of `config.json`.

## Configuration notes

- `capture.region`: relative to `capture.monitor`. Set width and height to 0 for the full monitor.
- `detection` sizes, areas, ratios and `ignore_rects`: measured on the downscaled work frame.
- `approach`, `verify`, and `tame` distances: measured in original capture pixels.
- `input.tame.type`: `key` or `mouse`. For mouse, `click_x` and `click_y` are absolute desktop pixels; `null, null` clicks at the current cursor.
- The `_readme` list in `config.json` repeats these unit notes.

## Tuning tips

- Bot locks on random red things: raise `confirm_frames`, raise `min_brown_ratio` or `min_fur_contact_ratio`, or mask HUD areas with `ignore_rects`.
- Real reindeer nose is missed: lower `confirm_frames`, `min_red_solidity`, `min_fill_ratio`, `min_brown_ratio`, or adjust the HSV values with `run_bot.bat --debug`.
- Steering is off-center: set `capture.region` to the game canvas.
- Tame key or movement keys wrong: change the `input` section.

## Change log

### Initial release
- Started from an Android/Kotlin request, which was cancelled and replaced by this Python version.
- Added `bot.py` with red-nose plus brown-fur detection, ROI tracking, the PATROL/APPROACH/TAME/RECOVER state machine, F8 stop key, and optional debug preview with HSV sliders.
- Added `config.json`, `requirements.txt`, `requirements-debug.txt`, `run_bot.bat`, and `.gitignore`.
- Committed and pushed to GitHub branch `freebuff/47c62a124b9eb6b29a9d8932` (commit `1711c89`).

### Detection fix and overlay
- Problem reported: the bot tracked many things that were not reindeer.
- Added compact shape fill check, red-pixel solidity check, fur contact check around the nose, fur-above-nose check, and higher fur defaults.
- Added multi-frame confirmation before lock and before reacquiring a lost target.
- Added `ignore_rects` to mask HUD areas.
- Added the topmost click-through game overlay and its `overlay` config section.
- Updated `config.json` and its notes.
- Committed and pushed to the same GitHub branch (commit `bcae19b`).

### Tampermonkey userscript
- The Python detection did not work well in the live game.
- Added `tamingio-reindeer-head.user.js`. It hooks `CanvasRenderingContext2D.drawImage` at page start, finds draws of the reindeer head sprite `img/h/0dc6bb1893e2f75ce84d1080.png`, and draws a green box over each head on a click-through overlay.
- The box follows canvas scale, CSS size, camera transform, rotation, and flips.
- Added a badge with the found count, an F2 hotkey, click-to-toggle, and a warning if WebGL mode is on.
- The script only draws boxes for now. It does not send keys or tame.

### Local port for Python
- Changed the userscript header to use `GM_xmlhttpRequest` and `@connect 127.0.0.1` / `@connect localhost`, and hooked the page canvas classes through `unsafeWindow`.
- The userscript now POSTs a JSON packet to `http://127.0.0.1:8765/reindeer`. It sends on change (max 10 Hz) and as a 0.5 s heartbeat. The packet holds box positions and centers in viewport pixels, viewport size, browser window position, and the found count.
- Added `port 8765: OK/OFFLINE` to the badge.
- Added `reindeer_receiver.py` with `POST /reindeer`, `GET /reindeer`, `GET /health`, `start_in_thread()` and `latest()` for future Python scripts.

### Auto-walk and Q spam script
- Added `tame_from_port.py`. It starts the receiver in the same process and reads the newest packet.
- Picks the reindeer box nearest the viewport center, holds W/A/S/D toward it, stops an axis inside the deadzone, and taps Q at a steady rate while the target is fresh.
- Releases all keys on lost or stale targets, disabled boxes, F8, Ctrl+C, or errors.
- Starts with a countdown to focus the browser, and prints short status lines when the chosen keys change.

### UI and Windows launcher
- Added `TameWorker` to `tame_from_port.py`: a background thread that owns the receiver, countdown, controller, F8 listener, and key release, and shares a small status snapshot.
- Added `tame_ui.py`: a tkinter window with Start, Stop, Close, live status, port state, and editable port, delay, Q interval, deadzone, and Q key fields.
- Added `run_tame.bat`, `requirements-tame.txt`, and `.venv-tame/` to `.gitignore`. The launcher creates a small local environment with `pynput` and opens the UI.

### Userscript and helper v0.2.0
- Upgraded the userscript to `0.2.0`: adds `script_version`, top-level `canvas` rect, diagnostics (`head_total_draws`, `head_draws_per_sec`, `head_src`, `webgl`, and up to 25 seen `img/h/` images with hash, width, height, and draws), the `X-Reindeer-Token` header, ImageBitmap source tracking for hash discovery, largest-canvas selection for the canvas rect, and a `BAD TOKEN` badge state.
- Upgraded `reindeer_receiver.py` to protocol v2: requires `X-Reindeer-Token` on POST (403 otherwise), allows CORS only for `https://taming.io`, limits bodies to 128 KiB, and stores/cleans the new fields.
- Rewrote `tame_from_port.py` with `FocusGuard` (Windows foreground title must contain "Taming"; fails open elsewhere), canvas center plus offset, smoothing with a far-jump reset and optional lead, stationary wait before Q, stuck detection and sideways sidestep, optional patrol, packet recording (`reindeer_log.jsonl`), `DryRunKeyboard`, `ReplayWorker`, and new CLI flags.
- Rewrote `tame_ui.py`: all new settings, focus/patrol/record checkboxes, Start/Stop/Replay/Close buttons, status and diagnostics labels, WebGL warning, userscript version mismatch warning, seen hash logging, mini-map canvas, and selectable event log.
- Added `README.md` with setup steps and the raw userscript install link. Updated `.gitignore` to ignore `reindeer_log*.jsonl`.

### Documentation
- Added this `delog.md`.

## Checks done

- Latest v0.2.0 checks in the Linux VM: `node --check tamingio-reindeer-head.user.js`; `python3 -m py_compile tame_from_port.py tame_ui.py reindeer_receiver.py`.
- Receiver tests pass: health, missing/bad token 403, valid token POST/GET, new fields cleaned, 400 on bad/empty/non-object JSON, 404, CORS preflight allowed only for `https://taming.io`, and no CORS header for other origins.
- Controller tests pass with a fake keyboard: walking and no Q while far, wait-until-still then Q timing, reset of still timer on small movement, focus pause and resume, canvas rect center plus offset, smoothing with lead and far-jump reset, stuck sidestep for horizontal and vertical targets, progress resetting the stuck timer, patrol timing and stop on target/stale/off packets, and key release on stale/off/no packet.
- Worker/replay/CLI tests pass: receiver-to-worker tracking, recording `reindeer_log.jsonl`, focus pause, stop releasing keys, replay finishing and counting simulated Q taps, replay failure on empty/missing log, replay stop, port conflict error, keyboard setup error, countdown stop freeing the port, and new CLI flags/defaults.
- Userscript browser test passes on a fake canvas2d page with a mocked `GM_xmlhttpRequest`: boxes at scaled/translated positions, top-level canvas rect, version `0.2.0`, token header, head draw total/rate, seen image hashes, WebGL warning, F2 toggle, `OK` and `BAD TOKEN` badge states, and no page errors.
- `tame_ui.py` logic test passes with a stub tkinter module: window construction, setting validation, worker/replay argument passing, status/diagnostics/version warning/seen-image log lines, WebGL warning, mini-map drawing calls, event log trimming, Stop/error/replay flows, and close stopping the worker. `run_tame.bat` keeps CRLF line endings.

### Earlier checks

- `python -m py_compile bot.py` passes.
- `config.json` parses and matches the program defaults.
- Synthetic frame tests passed for: reindeer detection, rejection of red-only objects, apples with trunks below, hollow red rings, ignored areas, frame confirmation, moving or flickering candidates, lock loss and reacquire, state transitions, and overlay coordinate mapping.
- Measured on synthetic 960x540 frames in a Linux VM (not a low-end Windows PC): full scan about 1.56 ms, ROI scan about 0.37 ms, 100/100 hits.
- Userscript syntax check (`node --check`) passes.
- Userscript browser test passes on a fake canvas2d game page: it boxes two scaled, rotated/translated head draws at the correct screen positions, ignores a non-head image, and F2 and badge click toggle the boxes off and on.
- Userscript port test passes with a fake `GM_xmlhttpRequest`: it posts JSON to `http://127.0.0.1:8765/reindeer` with the correct box centers, sends an empty list after F2 turns boxes off, and shows `OK` or `OFFLINE` in the badge.
- Receiver test passes with a live local server: health check, POST, GET latest, invalid JSON and 404 responses, bad box skip, and data cleanup.
- `tame_from_port.py` tests pass with a fake keyboard and the real receiver: direction keys for each side, nearest box choice, Q tap timing, no duplicate key presses, key release on stale/empty/disabled packets, configurable spam key, and a full receiver-to-controller packet.
- `TameWorker` tests pass with a fake keyboard and the real receiver: normal start, target tracking, stale-target key release, stop and key release, port-in-use error, stop during countdown, and keyboard setup error.
- `tame_ui.py` compiles with `py_compile`. `run_tame.bat` has CRLF line endings.

## Not verified yet

- The tkinter window was not opened or viewed because the Linux VM has no tkinter or display. Check the layout, buttons, labels, checkboxes, mini-map, and error boxes on Windows.
- `run_tame.bat` was not run on Windows. Check that `.venv-tame` is created, `pynput` installs, and the UI opens.
- `tame_from_port.py` was not tested with real key presses on Windows or in live Taming.io. Check that WASD/Q reach the game, that the focus pause works with your browser window title, and that the still/sidestep/patrol behavior feels right in play. Use `--spam-key` if the game binding is different.
- The Windows foreground focus guard (`GetForegroundWindow` / `GetWindowTextW`) was not run on Windows; only an injectable fake probe was tested.
- The userscript v0.2.0 was not tested on live Taming.io or in real Tampermonkey. Check that boxes appear on real reindeer, that the badge shows `port 8765: OK`, and that Enable WebGL is off.
- The seen image hash list was tested only on a fake canvas page. If a reindeer skin is not boxed, copy its hash from the UI log into `HEAD_HASHES`.
- Real recordings and replay timing were tested only with generated packets, not a long live session.
- `GET /reindeer` and `/health` are still open to any page that can reach the local port; only POST requires the token, and CORS headers are restricted to `https://taming.io`.
- If no boxes appear on live Taming.io, the game may pre-render the head at a different URL or draw it through another route. Send the badge text and any console messages to fix it.
- The Windows `.bat` file was not run on Windows.
- The real `pynput` key hook and F8 key were not tested on Windows.
- The overlay window was not viewed on Windows. Check that it appears and that clicks pass through.
- Detection was not tested against live Taming.io frames. The HSV values and fur defaults may need tuning with `run_bot.bat --debug`.
- The GitHub branch was not merged into `main` by the assistant. Open a pull request from the branch and merge it to update `main`.

## Safety

Use this helper only where the game rules and the service allow automation. The bot sends real keyboard and mouse input. Keep F8 ready to stop it.
