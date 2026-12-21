const ticks = new Intl.NumberFormat(undefined, {maximumSignificantDigits: 6, useGrouping: false});
const channelClickTolerance = 18; // CSS pixels
const intervalColors = {fit: '--accepted', edit: '--removal-color'};
const traceColors = {
    'Scan': '--residual-color', 'Fit samples': '--continuum-color', 'Baseline': '--fit-color',
    'Current residual': '--residual-color', 'Stack mean': '--stack-color', 'Current spectrum': '--spectrum',
    'I': '--spectrum', 'V': '--blue', 'LHC': '--fit-color', 'RHC': '--accepted',
    'Observation epoch': '--fit-color', 'ON': '--blue', 'OFF': '--stack-color',
};

function marks(first, last, pixels) {
    const approx = (last - first) / Math.max(2, pixels / 75);
    const power = 10 ** Math.floor(Math.log10(approx));
    const step = ([1, 2, 2.5, 5, 10].find(value => value >= approx / power) || 10) * power;
    if (!Number.isFinite(step) || step <= 0) return [];
    const result = [];
    for (let i = Math.ceil(first / step); i <= Math.floor(last / step); i++) result.push(i * step);
    return result;
}

export class SpectrumPlot {
    constructor(canvas, select, inspect) {
        this.canvas = canvas;
        this.select = select;
        this.inspect = inspect;
        this.legend = canvas.parentElement.querySelector('.legend');
        this.camera = new Map();
        this.vertical = new Map();
        this.hiddenSeries = new Map();
        this.tool = 'pan';
        this.markers = [];
        new ResizeObserver(() => this.redraw()).observe(canvas);
        canvas.addEventListener('wheel', event => this.zoom(event), {passive: false});
        canvas.addEventListener('pointerdown', event => this.start(event));
        canvas.addEventListener('pointermove', event => this.move(event));
        canvas.addEventListener('pointerup', event => this.end(event));
        canvas.addEventListener('pointercancel', () => { this.drag = null; this.clearHover(); this.redraw(); });
        canvas.addEventListener('pointerleave', () => this.clearHover());
        canvas.addEventListener('contextmenu', event => event.preventDefault());
        canvas.addEventListener('dblclick', () => { if (this.tool === 'pan') this.reset(); });
    }

    linkX(peer) {
        this.peer = peer;
        peer.peer = this;
    }

    clearSession() {
        this.camera.clear();
        this.vertical.clear();
        this.hiddenSeries.clear();
        this.reset();
    }

    fill(data, key) {
        if (data === this.data && key === this.key) return;
        if (key !== this.key || !data) this.crosshair = this.drag = null;
        if (!data) this.hover = null;
        this.key = key;
        this.data = data;
        if (this.inspect) this.canvas.style.cursor = this.thresholdCursor ? 'crosshair' : '';
        this.canvas.parentElement.hidden = !data;
        this.legend.replaceChildren(...(data?.traces || []).map(trace => {
            const label = document.createElement('button');
            label.type = 'button';
            label.style.setProperty('--trace', `var(${this.color(trace)})`);
            label.textContent = trace.legendLabel ?? trace.name;
            label.setAttribute('aria-pressed', String(!this.isHidden(trace)));
            label.addEventListener('click', () => {
                if (!this.hiddenSeries.has(this.key)) this.hiddenSeries.set(this.key, new Map());
                const hidden = !this.isHidden(trace);
                this.hiddenSeries.get(this.key).set(trace.name, hidden);
                label.setAttribute('aria-pressed', String(!hidden));
                this.redraw();
            });
            return label;
        }));
        this.redraw();
    }

    color(trace) { return trace.color || traceColors[trace.name] || '--blue'; }
    isHidden(trace) { return this.hiddenSeries.get(this.key)?.get(trace.name) ?? Boolean(trace.initially_hidden); }

    setTool(tool, markers, selectionMethod) {
        if (tool !== this.tool) this.crosshair = null;
        this.tool = tool;
        this.markers = markers;
        this.selectionMethod = selectionMethod;
        this.canvas.style.cursor = tool === 'pan' && this.canvas.id !== 'final-plot' ? 'grab' : 'crosshair';
        this.redraw();
    }

    reset() {
        this.camera.delete(this.key);
        this.vertical.delete(this.key);
        if (this.peer?.data) {
            this.peer.camera.delete(this.peer.key);
            this.peer.redraw();
        }
        this.redraw();
    }

    domain() {
        if (this.data.domain) return this.data.domain;
        const axes = [this.data.x, ...this.data.traces.map(trace => trace.x).filter(Boolean)];
        const low = Math.min(...axes.map(axis => axis[0])), high = Math.max(...axes.map(axis => axis.at(-1)));
        const margin = (high - low) * 0.022 || 0.5;
        return [low - margin, high + margin];
    }

    range() { return this.camera.get(this.key) || this.domain(); }

    setRange(first, last) {
        this.camera.set(this.key, [first, last]);
        if (this.peer?.data) {
            this.peer.camera.set(this.peer.key, [first, last]);
            this.peer.redraw();
        }
        this.redraw();
    }

    setCrosshair(value) {
        if (!this.select || this.crosshair === value || this.tool === 'pan') return;
        this.crosshair = value;
        if (this.peer?.select) {
            this.peer.crosshair = value;
            this.peer.redraw();
        }
        this.redraw();
    }

    clearHover() {
        this.setCrosshair(null);
        if (this.thresholdCursor) {
            this.canvas.style.cursor = '';
            this.redraw();
        }
        this.hover = null;
    }

    get thresholdCursor() { return this.data?.thresholdMode ? this.hover : null; }

    inPlot(x, y) {
        return x >= this.left && x <= this.right && y >= this.top && y <= this.bottom;
    }

    pixel(event) { return event.clientX - this.canvas.getBoundingClientRect().left; }
    pixelY(event) { return event.clientY - this.canvas.getBoundingClientRect().top; }

    coordinate(pixel) {
        const [first, last] = this.range();
        const fraction = Math.max(0, Math.min(1, (pixel - this.left) / (this.right - this.left)));
        return first + fraction * (last - first);
    }

    zoom(event) {
        if (!this.data) return;
        const rect = this.canvas.getBoundingClientRect();
        const x = event.clientX - rect.left, y = event.clientY - rect.top;
        if (x < 0 || y < 0 || x > rect.width || y > rect.height) return;
        const withinX = x >= this.left && x <= this.right;
        const withinY = y >= this.top && y <= this.bottom;
        // The bottom and left strokes are one CSS pixel wide.
        const xAxis = withinX && y >= this.bottom - 0.5;
        const yAxis = withinY && x <= this.left + 0.5;
        if (!xAxis && !yAxis && !(withinX && withinY)) return;

        event.preventDefault();
        const zoomX = xAxis || (!yAxis && !event.shiftKey);
        const zoomY = !xAxis && (yAxis || !event.altKey);
        const [first, last] = this.range();
        const scale = Math.exp(Math.max(-150, Math.min(150, event.deltaY)) / 500);
        if (zoomX && (last - first) * scale < (this.data.x[1] - this.data.x[0]) * 8) return;
        if (zoomY && this.yView) {
            const [low, high] = this.vertical.get(this.key) || this.yView;
            const fraction = Math.max(0, Math.min(1, (this.bottom - y) / (this.bottom - this.top)));
            const anchor = low + (high - low) * fraction;
            this.vertical.set(this.key, [anchor + (low - anchor) * scale, anchor + (high - anchor) * scale]);
        }
        if (xAxis) {
            // Hold both displayed Y ranges before the new X window can autoscale them.
            for (const plot of [this, this.peer]) {
                if (plot?.data && plot.yView && !plot.vertical.has(plot.key)) {
                    plot.vertical.set(plot.key, plot.yView);
                }
            }
        }
        if (zoomX) {
            const center = this.coordinate(x);
            this.setRange(center + (first - center) * scale, center + (last - center) * scale);
        } else this.redraw();
    }

    start(event) {
        if (![0, 1, 2].includes(event.button) || !this.data || this.pixel(event) < this.left || this.pixel(event) > this.right) return;
        const x = this.pixel(event);
        this.drag = {x, end: x, y: this.pixelY(event), range: this.range(),
            yRange: this.vertical.get(this.key) || this.yView, method: this.selectionMethod,
            pan: event.button !== 0 || (this.tool === 'pan' && !this.data.thresholdMode)};
        this.canvas.setPointerCapture(event.pointerId);
    }

    move(event) {
        if (!this.data) return;
        const x = this.pixel(event);
        const y = this.pixelY(event);
        if (this.inspect) this.hover = this.inPlot(x, y) ? [x, y] : null;
        if (this.data.thresholdMode) {
            this.canvas.style.cursor = this.hover ? 'crosshair' : '';
            this.redraw();
        }
        if (!this.drag) {
            this.setCrosshair(x >= this.left && x <= this.right ? this.coordinate(x) : null);
            return;
        }
        this.drag.end = x;
        if (this.drag.pan) {
            const [first, last] = this.drag.range;
            const delta = (this.drag.x - this.drag.end) * (last - first) / (this.right - this.left);
            const [low, high] = this.drag.yRange;
            const dy = (y - this.drag.y) * (high - low) / (this.bottom - this.top);
            if (dy) this.vertical.set(this.key, [low + dy, high + dy]);
            this.setRange(first + delta, last + delta);
        } else if (this.drag.method === 'drag') this.redraw();
        else if (this.select && this.drag.method === 'click' &&
                 Math.hypot(x - this.drag.x, y - this.drag.y) > channelClickTolerance) {
            this.drag.exceededClickTolerance = true;
        }
    }

    end(event) {
        if (!this.drag || !this.data) return;
        const {x: start, y: startY, method, pan, exceededClickTolerance} = this.drag;
        const end = this.pixel(event);
        const y = this.pixelY(event);
        this.drag = null;
        if (!pan && this.select) {
            const a = this.coordinate(start), b = this.coordinate(end);
            if (method === 'drag' && Math.abs(end - start) > 4) {
                this.select.range(Math.min(a, b), Math.max(a, b));
            } else if (method === 'click' && !exceededClickTolerance && this.inPlot(start, startY) &&
                       Math.hypot(end - start, y - startY) <= channelClickTolerance) {
                this.select.bound(a, this.data.x);
            }
        } else if (this.inspect && Math.abs(end - start) <= 4) {
            const [low, high] = this.yView;
            const ordinate = this.inPlot(end, y) && Math.abs(y - startY) <= 4
                ? low + (high - low) * (this.bottom - y) / (this.bottom - this.top) : null;
            this.inspect(this.coordinate(end), ordinate, event.button);
        }
        this.redraw();
    }

    redraw() {
        if (this.frame) return;
        this.frame = requestAnimationFrame(() => {
            this.frame = null;
            this.draw();
        });
    }

    draw() {
        const {canvas, data} = this;
        if (!data || !canvas.clientWidth || !canvas.clientHeight) return;
        const width = canvas.clientWidth, height = canvas.clientHeight, ratio = devicePixelRatio || 1;
        const pixelWidth = Math.round(width * ratio), pixelHeight = Math.round(height * ratio);
        if (canvas.width !== pixelWidth) canvas.width = pixelWidth;
        if (canvas.height !== pixelHeight) canvas.height = pixelHeight;
        const c = canvas.getContext('2d');
        c.setTransform(ratio, 0, 0, ratio, 0, 0);
        c.clearRect(0, 0, width, height);
        const style = getComputedStyle(canvas), ink = style.color;
        const color = key => style.getPropertyValue(key).trim() || ink;
        const left = this.left = data.leftMargin ?? (data.unit ? 37 : 22), right = this.right = width - 1;
        const top = this.top = 2, bottom = this.bottom = height - (data.axis ? 39 : 19);
        if (right <= left || bottom <= top) return;
        const [first, last] = this.range();
        const position = value => left + (right - left) * (value - first) / (last - first);
        let min = Infinity, max = -Infinity;
        for (const trace of data.traces) {
            if (this.isHidden(trace)) continue;
            const axis = trace.x || data.x;
            trace.samples.forEach((value, i) => {
                if (axis[i] < first || axis[i] > last || !Number.isFinite(value)) return;
                min = Math.min(min, value);
                max = Math.max(max, value);
            });
        }
        if (min === Infinity) { min = 0; max = 1; }
        if (min === max) { min -= Math.abs(min) * 0.6 || 1; max += Math.abs(max) * 0.6 || 1; }
        let margin = (max - min) * 0.06;
        if (this.autoY) {
            const ordinate = this.autoY.filter(Number.isFinite);
            const low = Math.min(...ordinate), high = Math.max(...ordinate);
            if (high > low) { min = low; max = high; margin = 2 * (high - low); }
        }
        [min, max] = this.yView = this.vertical.get(this.key) || [min - margin, max + margin];
        const heightAt = value => bottom - (bottom - top) * (value - min) / (max - min);
        const xTicks = marks(first, last, right - left), yTicks = marks(min, max, (bottom - top) * 1.6);
        c.save();
        c.beginPath(); c.rect(left, top, right - left, bottom - top); c.clip();
        c.strokeStyle = ink;
        c.globalAlpha = 0.13;
        c.beginPath();
        for (const tick of xTicks) { const pixel = position(tick); c.moveTo(pixel, top); c.lineTo(pixel, bottom); }
        for (const tick of yTicks) { const pixel = heightAt(tick); c.moveTo(left, pixel); c.lineTo(right, pixel); }
        c.stroke(); c.globalAlpha = 1;
        if (Number.isFinite(data.threshold)) {
            c.fillStyle = color('--blue');
            c.fillRect(left, heightAt(data.threshold) - 1 / ratio, right - left, 2 / ratio);
        }
        if (this.drag?.method === 'drag' && !this.drag.pan) {
            c.fillStyle = color(intervalColors[this.tool]);
            c.globalAlpha = 0.25;
            c.fillRect(Math.min(this.drag.x, this.drag.end), top, Math.abs(this.drag.end - this.drag.x), bottom - top);
            c.globalAlpha = 1;
        }
        for (const trace of data.traces) {
            if (this.isHidden(trace)) continue;
            c.strokeStyle = color(this.color(trace));
            c.lineWidth = trace.name === 'Baseline' ? 2 : 1;
            c.beginPath();
            let connected = false;
            const axis = trace.x || data.x;
            trace.samples.forEach((value, i) => {
                const x = position(axis[i]);
                if (!Number.isFinite(value) || x < left - 12 || x > right + 12) { connected = false; return; }
                const y = heightAt(value);
                if (trace.points) {
                    c.fillStyle = color(trace.colors?.[i] || this.color(trace));
                    const size = trace.size || 3;
                    c.beginPath(); c.arc(x, y, size, 0, Math.PI * 2); c.fill();
                } else {
                    if (connected) c.lineTo(x, y); else c.moveTo(x, y);
                    connected = true;
                }
            });
            if (!trace.points) {
                if (trace.name === 'Baseline') {
                    c.strokeStyle = color('--plot-background');
                    c.lineWidth = 4;
                    c.stroke();
                    c.strokeStyle = color(this.color(trace));
                    c.lineWidth = 2;
                }
                c.stroke();
            }
        }
        // Qt's cosmetic pen covers two device pixels with a 10 on, 2 off dash.
        const pixelTop = Math.ceil(top * ratio), pixelBottom = Math.floor(bottom * ratio);
        c.setTransform(1, 0, 0, 1, 0, 0);
        const marker = (value, role, dashed = false) => {
            if (!Number.isFinite(value)) return;
            const x = Math.round(position(value) * ratio) - 1;
            c.fillStyle = color(role);
            if (dashed) {
                for (let y = pixelTop; y < pixelBottom; y += 12) {
                    c.fillRect(x, y, 2, Math.min(10, pixelBottom - y));
                }
            } else c.fillRect(x, pixelTop, 2, pixelBottom - pixelTop);
        };
        marker(this.crosshair, '--crosshair');
        marker(data.cursor, '--cursor-color');
        for (const {bounds, tool} of this.markers) {
            for (const value of bounds) marker(value, intervalColors[tool], true);
        }
        if (this.thresholdCursor) {
            const [x, y] = this.thresholdCursor;
            c.fillStyle = color('--crosshair');
            c.fillRect(Math.round(x * ratio), pixelTop, 1, pixelBottom - pixelTop);
            c.fillRect(Math.ceil(left * ratio), Math.round(y * ratio), Math.floor((right - left) * ratio), 1);
        }
        c.restore();
        c.lineWidth = 1;
        c.strokeStyle = c.fillStyle = ink;
        c.font = '12px DejaVu Sans, system-ui'; c.textBaseline = 'middle'; c.textAlign = 'right';
        c.strokeRect(left, top, right - left, bottom - top);
        for (const tick of yTicks) c.fillText(ticks.format(tick), left - 4, heightAt(tick));
        if (data.unit) {
            c.save(); c.translate(5, (top + bottom) / 2); c.rotate(-Math.PI / 2); c.textAlign = 'center'; c.fillText(data.unit, 0, 0); c.restore();
        }
        c.textAlign = 'center';
        for (const tick of xTicks) c.fillText(ticks.format(tick), position(tick), bottom + 12);
        if (data.axis) c.fillText(data.axis, (left + right) / 2, bottom + 30);
    }
}
