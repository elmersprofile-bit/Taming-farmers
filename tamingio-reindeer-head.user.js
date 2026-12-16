// ==UserScript==
// @name         Taming.io Reindeer Head Boxes
// @namespace    https://github.com/elmersprofile-bit/Taming-farmers
// @version      0.1.0
// @description  Draws a box around wild reindeer heads in Taming.io.
// @author       elmersprofile-bit
// @match        https://taming.io/*
// @match        https://*.taming.io/*
// @run-at       document-start
// @grant        none
// ==/UserScript==

(function () {
    'use strict';

    // Reindeer head sprite URL: https://taming.io/img/h/0dc6bb1893e2f75ce84d1080.png
    // Add more hashes here if baby/adult/boss reindeer use other head images.
    const HEAD_HASHES = ['0dc6bb1893e2f75ce84d1080'];
    const HEAD_URL_RE = new RegExp('img/h/(?:' + HEAD_HASHES.join('|') + ')\\.png');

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

    // ImageBitmaps created from the head image.
    const headBitmaps = new WeakSet();
    // Canvases that were given a WebGL context (the hook does not work there).
    const webglCanvases = new WeakSet();

    function isHeadImage(source) {
        if (!source || typeof HTMLImageElement === 'undefined') return false;
        if (!(source instanceof HTMLImageElement)) return false;
        const src = source.currentSrc || source.src || '';
        return HEAD_URL_RE.test(src);
    }

    function isHeadSource(source) {
        return isHeadImage(source) || (source && headBitmaps.has(source));
    }

    // ---------------------------------------------------------------------
    // Canvas hooks
    // ---------------------------------------------------------------------

    const origCreateImageBitmap = window.createImageBitmap;
    if (typeof origCreateImageBitmap === 'function') {
        window.createImageBitmap = function (source) {
            const result = origCreateImageBitmap.apply(this, arguments);
            try {
                if (isHeadImage(source) && result && typeof result.then === 'function') {
                    result.then(function (bitmap) {
                        headBitmaps.add(bitmap);
                    }, function () {});
                }
            } catch (err) {
                // Never let the helper break the game.
            }
            return result;
        };
    }

    const origGetContext = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (type) {
        const ctx = origGetContext.apply(this, arguments);
        try {
            if (ctx && typeof type === 'string' && type.toLowerCase().indexOf('webgl') !== -1) {
                webglCanvases.add(this);
            }
        } catch (err) {
            // Ignore.
        }
        return ctx;
    };

    function recordBox(ctx, args) {
        if (!enabled) return;
        const source = args[0];
        if (!source || !isHeadSource(source)) return;

        const canvas = ctx.canvas;
        if (!canvas || canvas === overlayCanvas || !canvas.isConnected) return;

        const rect = canvas.getBoundingClientRect();
        if (rect.width < MIN_CANVAS_SIZE || rect.height < MIN_CANVAS_SIZE) return;
        if (!canvas.width || !canvas.height) return;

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

        pending.push(box);
        seenHeadDraws++;
    }

    const origDrawImage = CanvasRenderingContext2D.prototype.drawImage;
    CanvasRenderingContext2D.prototype.drawImage = function () {
        try {
            recordBox(this, arguments);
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
        label.title = 'Click or press F2 to toggle reindeer head boxes';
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
            if (!webglCanvases.has(c)) continue;
            const r = c.getBoundingClientRect();
            if (r.width >= 200 && r.height >= 200) return true;
        }
        return false;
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
