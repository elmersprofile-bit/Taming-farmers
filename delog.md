# Project Log: Taming.io Reindeer Helper

## What this project is

A helper project for **Taming.io**. There are two versions:

- **Tampermonkey userscript (current):** runs in the browser and draws a box around reindeer heads. It hooks the game canvas and watches for the in-game reindeer head image (`img/h/0dc6bb1893e2f75ce84d1080.png`). It finds the exact draw position, so it does not guess colors.
- **Python bot (earlier):** captures the screen and looks for a red nose and brown fur. It can walk toward a reindeer and press the tame key. The live game did not detect well with this method, so the userscript is now the first step.

The Python bot uses only OpenCV, NumPy, mss, and pynput. It does not use neural networks or a trained model.

## Files

| File | Purpose |
| --- | --- |
| `tamingio-reindeer-head.user.js` | Tampermonkey userscript. Draws boxes over reindeer heads in the browser and sends head positions to a local port. F2 or a click on the badge turns boxes on or off. |
| `reindeer_receiver.py` | Small local HTTP server on `127.0.0.1:8765`. Receives and stores the newest reindeer position JSON for Python scripts. |
| `bot.py` | Python bot: capture, detection, tracker, state machine, input control, F8 stop key, debug preview, game overlay. |
| `config.json` | User settings: capture area, FPS, colors, movement keys, tame key, timing, overlay. |
| `run_bot.bat` | One-click Windows launcher. It creates a local `.venv`, installs packages, starts `bot.py`, and pauses on errors. |
| `requirements.txt` | Packages for normal runs (`opencv-python-headless`). |
| `requirements-debug.txt` | Packages for `--debug` runs (`opencv-python` with window support). |
| `.gitignore` | Ignores `.venv/`, `.venv-debug/`, and Python cache files. |
| `delog.md` | This project log. |

## How to install the userscript

1. Install the Tampermonkey browser extension.
2. Open the Tampermonkey dashboard, choose **Create a new script**, and paste the contents of `tamingio-reindeer-head.user.js`. Save it.
3. Open https://taming.io and start a game. Use the normal canvas renderer: turn **Enable WebGL** off in the game graphics settings.
4. When a reindeer is on screen, a green box and the word `REINDEER` appear around its head.
5. Press **F2** or click the badge at the top left to toggle the boxes.

The badge shows how many heads are found. If it says `WebGL is ON`, turn off Enable WebGL in Taming.io so the userscript can see the canvas draws.

If baby, adult, or boss reindeer use other head images, add their image hashes to `HEAD_HASHES` at the top of the script.

## Sending positions to Python (local port)

The userscript sends JSON to `http://127.0.0.1:8765/reindeer` with Tampermonkey's `GM_xmlhttpRequest`. This avoids browser cross-origin and local-network blocks. The script declares `@connect 127.0.0.1` and `@connect localhost` in its header. If Tampermonkey asks to allow the connection, choose allow.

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
  "time": 1234567890,
  "viewport": {"width": 1000, "height": 700},
  "screen": {"x": 0, "y": 0, "dpr": 1},
  "enabled": true,
  "count": 1,
  "boxes": [
    {"x": 316.5, "y": 107.5, "w": 107, "h": 105, "cx": 370, "cy": 160}
  ]
}
```

Box values are CSS pixels in the browser page viewport. `cx` and `cy` are the box center. `x`, `y` are the top-left corner. `screen.x` and `screen.y` are the browser window position, and `dpr` is the device pixel ratio.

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

### Documentation
- Added this `delog.md`.

## Checks done

- `python -m py_compile bot.py` passes.
- `config.json` parses and matches the program defaults.
- Synthetic frame tests passed for: reindeer detection, rejection of red-only objects, apples with trunks below, hollow red rings, ignored areas, frame confirmation, moving or flickering candidates, lock loss and reacquire, state transitions, and overlay coordinate mapping.
- Measured on synthetic 960x540 frames in a Linux VM (not a low-end Windows PC): full scan about 1.56 ms, ROI scan about 0.37 ms, 100/100 hits.
- Userscript syntax check (`node --check`) passes.
- Userscript browser test passes on a fake canvas2d game page: it boxes two scaled, rotated/translated head draws at the correct screen positions, ignores a non-head image, and F2 and badge click toggle the boxes off and on.
- Userscript port test passes with a fake `GM_xmlhttpRequest`: it posts JSON to `http://127.0.0.1:8765/reindeer` with the correct box centers, sends an empty list after F2 turns boxes off, and shows `OK` or `OFFLINE` in the badge.
- Receiver test passes with a live local server: health check, POST, GET latest, invalid JSON and 404 responses, bad box skip, and data cleanup.

## Not verified yet

- The userscript was not tested on live Taming.io. Check that boxes appear on a real reindeer, and that Enable WebGL is off.
- The local port send was not tested from real Tampermonkey on live Taming.io. Check that the Tampermonkey connection prompt is allowed and the badge shows `port 8765: OK` while `reindeer_receiver.py` runs.
- If no boxes appear on live Taming.io, the game may pre-render the head at a different URL or draw it through another route. Send the badge text and any console messages to fix it.
- The Windows `.bat` file was not run on Windows.
- The real `pynput` key hook and F8 key were not tested on Windows.
- The overlay window was not viewed on Windows. Check that it appears and that clicks pass through.
- Detection was not tested against live Taming.io frames. The HSV values and fur defaults may need tuning with `run_bot.bat --debug`.
- The GitHub branch was not merged into `main` by the assistant. Open a pull request from the branch and merge it to update `main`.

## Safety

Use this helper only where the game rules and the service allow automation. The bot sends real keyboard and mouse input. Keep F8 ready to stop it.
