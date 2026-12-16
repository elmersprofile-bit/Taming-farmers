// ==UserScript==
// @name         Taming.io Reindeer Head Boxes
// @namespace    https://github.com/elmersprofile-bit/Taming-farmers
// @version      0.2.0
// @description  Draws a box around wild reindeer heads in Taming.io and sends positions and diagnostics to a local port.
// @author       elmersprofile-bit
// @match        https://taming.io/*
// @match        https://*.taming.io/*
// @run-at       document-start
// @grant        GM_xmlhttpRequest
// @grant        unsafeWindow
// @connect      127.0.0.1
// @connect      localhost
// ==/UserScript==

(function () {
    'use strict';

    const SCRIPT_VERSION = '0.2.0';
    const PROTOCOL_TOKEN = 'tamingio-reindeer-helper-v2';

    // With Tampermonkey grants the script runs in a sandbox, so hook the
    // page's own canvas classes through unsafeWindow.
    const pageWindow = (typeof unsafeWindow !== 'undefined' && unsafeWindow) ? unsafeWindow : window;

    // Reindeer head sprite URL: https://taming.io/img/h/0dc6bb1893e2f75ce84d1080.png
    // Add more hashes here if baby/adult/boss reindeer or pet skins use other
    // head images. Use the seen image list in the Python UI to find hashes.
    const HEAD_HASHES = ['0dc6bb1893e2f75ce84d1080'];
    const HEAD_URL_RE = new RegExp('img/h/(?:' + HEAD_HASHES.join('|') + ')\\.png');
    const IMG_HASH_RE = /img\/h\/([A-Za-z0-9_-]+)\.png/;

    // Local port for Python: POST http://127.0.0.1:<LOCAL_PORT>/reindeer
    // Change LOCAL_PORT here and pass the same port to the Python helper.
    const LOCAL_PORT = 8765;
    const LOCAL_URL = 'http://127.0.0.1:' + LOCAL_PORT + '/reindeer';
    const SEND_INTERVAL_MS = 100;
    const SEND_HEARTBEAT_MS = 500;
    const MAX_SEEN_IMAGES = 100;

    const BOX_MARGIN = 2;
    const BOX_TTL_MS = 150;
    const MIN_CANVAS_SIZE = 120;

    let enabled = true;
    let overlayRoot = null;
    let overlayCanvas = null;
    let overlayCtx = null;
    let badge = null;
    let overlayW = 0;
    let overlayH = 0;
    let pending = [];
    let live = [];
    let lastBadgeAt = 0;
    let lastBadgeText = '';
    let seenHeadDraws = 0;
    let lastHeadSrc = '';
    let lastHeadCanvas = null;
    let gameCanvasRect = null;
    let lastPayloadAt = 0;
    let lastHeadDrawsAt = 0;
    let headDrawsPerSec = 0;
    let portStatus = 'waiting'; // 'waiting' | 'ok' | 'offline' | 'forbidden'
    let lastSendAt = -1e9;
    let lastSentAt = -1e9;
    let lastStateKey = '';

    // ImageBitmaps created from the head image.
    const headBitmaps = new WeakSet();
    // Original image URL for ImageBitmaps, so hash discovery also works when
    // the game pre-decodes sprites with createImageBitmap.
    const bitmapSrcs = new WeakMap();
    // Images from img/h/ drawn on the main canvas, for hash discovery.
    const seenImages = new Map();

    function isHeadImage(source) {
        if (!source || source.tagName !== 'IMG') return false;
        const src = source.currentSrc || source.src || '';
        return HEAD_URL_RE.test(src);
    }

    function isHeadSource(source) {
        return isHeadImage(source) || (source && headBitmaps.has(source));
    }

    // ---------------------------------------------------------------------
    // Canvas hooks
    // ---------------------------------------------------------------------

    const origCreateImageBitmap = pageWindow.createImageBitmap;
    if (typeof origCreateImageBitmap === 'function') {
        pageWindow.createImageBitmap = function (source) {
            const result = origCreateImageBitmap.apply(this, arguments);
            try {
                if (result && typeof result.then === 'function') {
                    const sourceSrc = (source && (source.currentSrc || source.src)) || '';
                    result.then(function (bitmap) {
                        if (isHeadImage(source)) {
                            headBitmaps.add(bitmap);
                        }
                        if (sourceSrc) {
                            bitmapSrcs.set(bitmap, sourceSrc);
                        }
                    }, function () {});
                }
            } catch (err) {
                // Never let the helper break the game.
            }
            return result;
        };
    }

    const origGetContext = pageWindow.HTMLCanvasElement.prototype.getContext;
    pageWindow.HTMLCanvasElement.prototype.getContext = function (type) {
        const ctx = origGetContext.apply(this, arguments);
        try {
            if (ctx && typeof type === 'string' && type.toLowerCase().indexOf('webgl') !== -1 && this.setAttribute) {
                // An attribute is shared across Tampermonkey's sandbox and the page.
                this.setAttribute('data-trh-webgl', '1');
            }
        } catch (err) {
            // Ignore.
        }
        return ctx;
    };

    function round2(value) {
        return Math.round(value * 100) / 100;
    }

    function noteSeenImage(src, source) {
        const match = IMG_HASH_RE.exec(src);
        if (!match) return;
        const hash = match[1];
        let info = seenImages.get(hash);
        if (!info) {
            if (seenImages.size >= MAX_SEEN_IMAGES) return;
            info = {
                hash: hash,
                width: source.naturalWidth || source.width || 0,
                height: source.naturalHeight || source.height || 0,
                draws: 0
            };
            seenImages.set(hash, info);
        }
        info.draws++;
        if (!info.width) info.width = source.naturalWidth || source.width || 0;
        if (!info.height) info.height = source.naturalHeight || source.height || 0;
    }

    function describedSeenImages() {
        const list = [];
        seenImages.forEach(function (info) {
            list.push({
                hash: info.hash,
                width: info.width,
                height: info.height,
                draws: info.draws
            });
        });
        list.sort(function (a, b) { return b.draws - a.draws; });
        return list.slice(0, 25);
    }

    function recordBox(ctx, canvas, rect, args, source) {
        if (!enabled) return;
        if (!source || !isHeadSource(source)) return;

        let dx, dy, dw, dh;
        if (args.length === 3) {
            dx = args[1];
            dy = args[2];
            dw = source.naturalWidth || source.width || 0;
            dh = source.naturalHeight || source.height || 0;
        } else if (args.length === 5) {
            dx = args[1];
            dy = args[2];
            dw = args[3];
            dh = args[4];
        } else if (args.length === 9) {
            dx = args[5];
            dy = args[6];
            dw = args[7];
            dh = args[8];
        } else {
            return;
        }
        if (!(dw > 0) || !(dh > 0)) return;

        // Map the draw rectangle through the game's current canvas transform
        // (camera offset, rotation, flip), then from canvas pixels to CSS pixels.
        let m;
        try {
            m = ctx.getTransform();
        } catch (err) {
            return;
        }
        const scaleX = rect.width / canvas.width;
        const scaleY = rect.height / canvas.height;
        const corners = [
            [dx, dy],
            [dx + dw, dy],
            [dx, dy + dh],
            [dx + dw, dy + dh]
        ];
        let minX = Infinity;
        let minY = Infinity;
        let maxX = -Infinity;
        let maxY = -Infinity;
        for (let i = 0; i < corners.length; i++) {
            const cx = m.a * corners[i][0] + m.c * corners[i][1] + m.e;
            const cy = m.b * corners[i][0] + m.d * corners[i][1] + m.f;
            const sx = rect.left + cx * scaleX;
            const sy = rect.top + cy * scaleY;
            if (sx < minX) minX = sx;
            if (sy < minY) minY = sy;
            if (sx > maxX) maxX = sx;
            if (sy > maxY) maxY = sy;
        }

        const box = {
            x: minX,
            y: minY,
            w: maxX - minX,
            h: maxY - minY
        };
        if (box.w < 2 || box.h < 2) return;

        // Skip boxes that are fully off screen.
        if (maxX < 0 || maxY < 0 || minX > window.innerWidth || minY > window.innerHeight) return;

        if (isHeadImage(source)) {
            lastHeadSrc = source.currentSrc || source.src || '';
        } else if (headBitmaps.has(source)) {
            lastHeadSrc = bitmapSrcs.get(source) || lastHeadSrc;
        }
        pending.push(box);
        seenHeadDraws++;
    }

    function observeDraw(ctx, args) {
        const canvas = ctx.canvas;
        if (!canvas || canvas.id === 'trh-overlay-canvas' || !canvas.isConnected) return;
        const rect = canvas.getBoundingClientRect();
        if (rect.width < MIN_CANVAS_SIZE || rect.height < MIN_CANVAS_SIZE) return;
        if (!canvas.width || !canvas.height) return;

        // Prefer the largest visible canvas as the game canvas, so a small
        // HUD canvas drawn after the game canvas does not move the center.
        const area = rect.width * rect.height;
        let oldArea = 0;
        if (lastHeadCanvas && lastHeadCanvas.isConnected) {
            const oldRect = lastHeadCanvas.getBoundingClientRect();
            oldArea = oldRect.width * oldRect.height;
        }
        if (!lastHeadCanvas || !lastHeadCanvas.isConnected || area >= oldArea) {
            lastHeadCanvas = canvas;
            gameCanvasRect = {
                left: round2(rect.left),
                top: round2(rect.top),
                width: round2(rect.width),
                height: round2(rect.height)
            };
        }

        const source = args[0];
        if (!source) return;
        let src = '';
        if (source.tagName === 'IMG') {
            src = source.currentSrc || source.src || '';
        } else if (typeof source.src === 'string') {
            src = source.src;
        } else if (bitmapSrcs.has(source)) {
            src = bitmapSrcs.get(source) || '';
        }
        if (src) noteSeenImage(src, source);

        recordBox(ctx, canvas, rect, args, source);
    }

    const origDrawImage = pageWindow.CanvasRenderingContext2D.prototype.drawImage;
    pageWindow.CanvasRenderingContext2D.prototype.drawImage = function () {
        try {
            observeDraw(this, arguments);
        } catch (err) {
            // Never let the helper break the game.
        }
        return origDrawImage.apply(this, arguments);
    };

    // ---------------------------------------------------------------------
    // Overlay and badge
    // ---------------------------------------------------------------------

    function resizeOverlay() {
        if (!overlayCanvas || !overlayCtx) return;
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        overlayW = Math.max(1, window.innerWidth);
        overlayH = Math.max(1, window.innerHeight);
        overlayCanvas.width = Math.round(overlayW * dpr);
        overlayCanvas.height = Math.round(overlayH * dpr);
        overlayCanvas.style.width = overlayW + 'px';
        overlayCanvas.style.height = overlayH + 'px';
        overlayCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }

    function ensureUi() {
        if (overlayRoot || !document.body) return;
        const root = document.createElement('div');
        root.id = 'trh-overlay';
        root.style.cssText = [
            'position:fixed', 'left:0', 'top:0', 'width:100vw', 'height:100vh',
            'pointer-events:none', 'z-index:2147483646', 'overflow:hidden'
        ].join(';');

        const canvas = document.createElement('canvas');
        canvas.id = 'trh-overlay-canvas';
        canvas.style.cssText = [
            'position:absolute', 'left:0', 'top:0', 'width:100vw', 'height:100vh',
            'pointer-events:none'
        ].join(';');
        root.appendChild(canvas);

        const label = document.createElement('div');
        label.id = 'trh-badge';
        label.style.cssText = [
            'position:fixed', 'left:8px', 'top:8px', 'z-index:2147483647',
            'padding:4px 8px', 'border-radius:4px', 'background:rgba(0,0,0,0.78)',
            'color:#4ade80', 'font:bold 12px/1.4 Consolas,monospace',
            'cursor:pointer', 'user-select:none', 'pointer-events:auto',
            'white-space:nowrap', 'box-shadow:0 1px 4px rgba(0,0,0,0.5)'
        ].join(';');
        label.title = 'Click or press F2 to toggle reindeer head boxes (v' + SCRIPT_VERSION + ')';
        label.textContent = 'Reindeer boxes: ON [F2]';

        const stop = function (event) { event.stopPropagation(); };
        ['pointerdown', 'pointerup', 'mousedown', 'mouseup', 'click', 'dblclick'].forEach(function (name) {
            label.addEventListener(name, stop);
        });
        label.addEventListener('click', function () {
            setEnabled(!enabled);
        });

        document.body.appendChild(root);
        document.body.appendChild(label);

        overlayRoot = root;
        overlayCanvas = canvas;
        overlayCtx = canvas.getContext('2d');
        badge = label;
        resizeOverlay();
        window.addEventListener('resize', resizeOverlay);
    }

    function setEnabled(next) {
        enabled = !!next;
        if (!enabled) {
            pending = [];
            live = [];
            if (overlayCtx && overlayCanvas) {
                overlayCtx.clearRect(0, 0, overlayW, overlayH);
            }
        }
        lastBadgeAt = 0;
        lastSendAt = -1e9;
        lastSentAt = -1e9;
        lastStateKey = '';
    }

    function mergeLive(box, now) {
        for (let i = 0; i < live.length; i++) {
            const other = live[i];
            const dx = Math.abs((box.x + box.w / 2) - (other.x + other.w / 2));
            const dy = Math.abs((box.y + box.h / 2) - (other.y + other.h / 2));
            if (dx < 6 && dy < 6 &&
                Math.abs(box.w - other.w) < Math.max(6, other.w * 0.2) &&
                Math.abs(box.h - other.h) < Math.max(6, other.h * 0.2)) {
                other.x = box.x;
                other.y = box.y;
                other.w = box.w;
                other.h = box.h;
                other.t = now;
                return;
            }
        }
        box.t = now;
        live.push(box);
    }

    function hasVisibleWebglCanvas() {
        const canvases = document.querySelectorAll('canvas');
        for (let i = 0; i < canvases.length; i++) {
            const c = canvases[i];
            if (!c.hasAttribute('data-trh-webgl')) continue;
            const r = c.getBoundingClientRect();
            if (r.width >= 200 && r.height >= 200) return true;
        }
        return false;
    }

    function currentCanvasRect() {
        if (lastHeadCanvas && lastHeadCanvas.isConnected) {
            const r = lastHeadCanvas.getBoundingClientRect();
            if (r.width >= MIN_CANVAS_SIZE && r.height >= MIN_CANVAS_SIZE) {
                return {
                    left: round2(r.left),
                    top: round2(r.top),
                    width: round2(r.width),
                    height: round2(r.height)
                };
            }
        }
        return gameCanvasRect;
    }

    // ---------------------------------------------------------------------
    // Send positions and diagnostics to the local Python port
    // ---------------------------------------------------------------------

    function buildPayload() {
        const boxes = [];
        for (let i = 0; i < live.length; i++) {
            const b = live[i];
            boxes.push({
                x: round2(b.x),
                y: round2(b.y),
                w: round2(b.w),
                h: round2(b.h),
                cx: round2(b.x + b.w / 2),
                cy: round2(b.y + b.h / 2)
            });
        }

        const now = performance.now();
        if (lastPayloadAt > 0) {
            const dt = (now - lastPayloadAt) / 1000;
            if (dt > 0.001) {
                headDrawsPerSec = Math.round(((seenHeadDraws - lastHeadDrawsAt) / dt) * 10) / 10;
                lastHeadDrawsAt = seenHeadDraws;
                lastPayloadAt = now;
            }
        } else {
            lastPayloadAt = now;
            lastHeadDrawsAt = seenHeadDraws;
        }

        const canvas = currentCanvasRect();
        return {
            type: 'reindeer',
            script_version: SCRIPT_VERSION,
            time: Date.now(),
            viewport: { width: window.innerWidth, height: window.innerHeight },
            screen: {
                x: typeof window.screenX === 'number' ? window.screenX : 0,
                y: typeof window.screenY === 'number' ? window.screenY : 0,
                dpr: window.devicePixelRatio || 1
            },
            canvas: canvas,
            enabled: enabled,
            count: boxes.length,
            boxes: boxes,
            diagnostics: {
                head_total_draws: seenHeadDraws,
                head_draws_per_sec: headDrawsPerSec,
                head_src: lastHeadSrc,
                webgl: hasVisibleWebglCanvas(),
                seen_images: describedSeenImages()
            }
        };
    }

    function sendState(force) {
        if (typeof GM_xmlhttpRequest !== 'function') return;
        const now = performance.now();
        if (!force && now - lastSendAt < SEND_INTERVAL_MS) return;

        const payload = buildPayload();
        const stateKey = JSON.stringify({
            enabled: payload.enabled,
            viewport: payload.viewport,
            screen: payload.screen,
            canvas: payload.canvas,
            boxes: payload.boxes,
            diagnostics: payload.diagnostics
        });
        // Send changes at once, and resend the same data only as a slow heartbeat.
        if (!force && stateKey === lastStateKey && now - lastSentAt < SEND_HEARTBEAT_MS) return;

        lastSendAt = now;
        lastSentAt = now;
        lastStateKey = stateKey;
        try {
            GM_xmlhttpRequest({
                method: 'POST',
                url: LOCAL_URL,
                headers: {
                    'Content-Type': 'application/json',
                    'X-Reindeer-Token': PROTOCOL_TOKEN
                },
                data: JSON.stringify(payload),
                timeout: 1000,
                onload: function (res) {
                    if (res && res.status >= 200 && res.status < 300) {
                        portStatus = 'ok';
                    } else if (res && res.status === 403) {
                        portStatus = 'forbidden';
                    } else {
                        portStatus = 'offline';
                    }
                },
                onerror: function () {
                    portStatus = 'offline';
                },
                ontimeout: function () {
                    portStatus = 'offline';
                }
            });
        } catch (err) {
            portStatus = 'offline';
        }
    }

    function updateBadge(now) {
        if (!badge) return;
        if (now - lastBadgeAt < 200) return;
        lastBadgeAt = now;
        let text = 'Reindeer boxes: ' + (enabled ? 'ON' : 'OFF') + ' [F2]';
        if (enabled) {
            text += ' | found: ' + live.length;
            if (live.length === 0 && hasVisibleWebglCanvas()) {
                text += ' | WebGL is ON: turn it off in Taming.io graphics settings';
            }
        }
        if (typeof GM_xmlhttpRequest === 'function') {
            text += ' | port ' + LOCAL_PORT + ': ' + (
                portStatus === 'ok' ? 'OK' :
                portStatus === 'forbidden' ? 'BAD TOKEN' :
                portStatus === 'offline' ? 'OFFLINE' : '...'
            );
        }
        if (text !== lastBadgeText) {
            lastBadgeText = text;
            badge.textContent = text;
            badge.style.color = enabled ? '#4ade80' : '#9ca3af';
        }
    }

    function drawBox(ctx, box) {
        const x = box.x - BOX_MARGIN;
        const y = box.y - BOX_MARGIN;
        const w = box.w + BOX_MARGIN * 2;
        const h = box.h + BOX_MARGIN * 2;

        ctx.lineWidth = 4;
        ctx.strokeStyle = '#000000';
        ctx.strokeRect(x, y, w, h);
        ctx.lineWidth = 2;
        ctx.strokeStyle = '#00ff66';
        ctx.strokeRect(x, y, w, h);

        const label = 'REINDEER';
        ctx.font = 'bold 12px Consolas, monospace';
        const textW = ctx.measureText(label).width;
        const labelY = y - 18 >= 0 ? y - 18 : y + 2;
        ctx.fillStyle = 'rgba(0,0,0,0.8)';
        ctx.fillRect(x - 2, labelY, textW + 10, 16);
        ctx.fillStyle = '#00ff66';
        ctx.textBaseline = 'middle';
        ctx.fillText(label, x + 3, labelY + 8);
    }

    function tick() {
        requestAnimationFrame(tick);
        if (!document.body) return;
        if (!overlayRoot) ensureUi();
        if (!overlayCanvas || !overlayCtx) return;

        const now = performance.now();
        if (!enabled) {
            if (live.length || pending.length) {
                live = [];
                pending = [];
                overlayCtx.clearRect(0, 0, overlayW, overlayH);
            }
            updateBadge(now);
            sendState(false);
            return;
        }

        if (pending.length) {
            for (let i = 0; i < pending.length; i++) {
                mergeLive(pending[i], now);
            }
            pending = [];
        }
        live = live.filter(function (box) { return now - box.t < BOX_TTL_MS; });

        overlayCtx.clearRect(0, 0, overlayW, overlayH);
        for (let i = 0; i < live.length; i++) {
            drawBox(overlayCtx, live[i]);
        }
        updateBadge(now);
        sendState(false);
    }

    // Toggle with F2. Use capture so the game does not receive the key.
    window.addEventListener('keydown', function (event) {
        if (event.code === 'F2' || event.key === 'F2') {
            if (event.repeat) return;
            event.preventDefault();
            event.stopPropagation();
            setEnabled(!enabled);
        }
    }, true);

    requestAnimationFrame(tick);
})();
