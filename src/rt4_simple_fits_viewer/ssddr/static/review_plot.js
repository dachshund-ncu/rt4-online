const ticks = new Intl.NumberFormat(undefined, {maximumSignificantDigits: 6, useGrouping: false});
const intervalColors = {fit: '--continuum-color', edit: '--stack-color'};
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
        new ResizeObserver(() => this.draw()).observe(canvas);
        canvas.addEventListener('wheel', event => this.zoom(event), {passive: false});
        canvas.addEventListener('pointerdown', event => this.start(event));
        canvas.addEventListener('pointermove', event => this.move(event));
        canvas.addEventListener('pointerup', event => this.end(event));
        canvas.addEventListener('pointercancel', () => { this.drag = null; this.first = null; this.draw(); });
        canvas.addEventListener('pointerleave', () => this.setCrosshair(null));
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
        if (key !== this.key) this.first = null;
        this.key = key;
        this.data = data;
        this.canvas.parentElement.hidden = !data;
        this.legend.replaceChildren(...(data?.traces || []).map(trace => {
            const label = document.createElement('button');
            label.type = 'button';
            label.style.setProperty('--trace', `var(${this.color(trace)})`);
            label.textContent = trace.name;
            label.setAttribute('aria-pressed', String(!this.isHidden(trace)));
            label.addEventListener('click', () => {
                if (!this.hiddenSeries.has(this.key)) this.hiddenSeries.set(this.key, new Map());
                const hidden = !this.isHidden(trace);
                this.hiddenSeries.get(this.key).set(trace.name, hidden);
                label.setAttribute('aria-pressed', String(!hidden));
                this.draw();
            });
            return label;
        }));
        this.draw();
    }

    color(trace) { return trace.color || traceColors[trace.name] || '--blue'; }
    isHidden(trace) { return this.hiddenSeries.get(this.key)?.get(trace.name) ?? Boolean(trace.initially_hidden); }

    setTool(tool, markers) {
        if (tool !== this.tool) this.first = null;
        this.tool = tool;
        this.markers = markers;
        this.canvas.style.cursor = tool === 'pan' ? 'grab' : 'crosshair';
        this.draw();
    }

    reset() {
        this.camera.delete(this.key);
        this.vertical.delete(this.key);
        this.first = null;
        if (this.peer?.data) {
            this.peer.camera.delete(this.peer.key);
            this.peer.draw();
        }
        this.draw();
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
            this.peer.draw();
        }
        this.draw();
    }

    setCrosshair(value) {
        if (!this.select || this.crosshair === value || this.tool === 'pan') return;
        this.crosshair = value;
        if (this.peer?.select) {
            this.peer.crosshair = value;
            this.peer.draw();
        }
        this.draw();
    }

    pixel(event) { return event.clientX - this.canvas.getBoundingClientRect().left; }
    pixelY(event) { return event.clientY - this.canvas.getBoundingClientRect().top; }

    coordinate(pixel) {
        const [first, last] = this.range();
        const fraction = Math.max(0, Math.min(1, (pixel - this.left) / (this.right - this.left)));
        return first + fraction * (last - first);
    }

    zoom(event) {
        if (!this.data || this.pixel(event) < this.left || this.pixel(event) > this.right) return;
        event.preventDefault();
        const [first, last] = this.range();
        const center = this.coordinate(this.pixel(event));
        const scale = Math.exp(Math.max(-150, Math.min(150, event.deltaY)) / 500);
        if (!event.shiftKey && (last - first) * scale < (this.data.x[1] - this.data.x[0]) * 8) return;
        if (!event.altKey && this.yView) {
            const [low, high] = this.yView;
            const fraction = Math.max(0, Math.min(1, (this.bottom - this.pixelY(event)) / (this.bottom - this.top)));
            const anchor = low + (high - low) * fraction;
            this.vertical.set(this.key, [anchor + (low - anchor) * scale, anchor + (high - anchor) * scale]);
        }
        if (event.shiftKey) this.draw();
        else this.setRange(center + (first - center) * scale, center + (last - center) * scale);
    }

    start(event) {
        if (![0, 1, 2].includes(event.button) || !this.data || this.pixel(event) < this.left || this.pixel(event) > this.right) return;
        const x = this.pixel(event);
        this.drag = {x, end: x, y: this.pixelY(event), range: this.range(), yRange: this.yView, pan: this.tool === 'pan' || event.button !== 0};
        this.canvas.setPointerCapture(event.pointerId);
    }

    move(event) {
        if (!this.data) return;
        if (!this.drag) {
            const x = this.pixel(event);
            this.setCrosshair(x >= this.left && x <= this.right ? this.coordinate(x) : null);
            return;
        }
        this.drag.end = this.pixel(event);
        if (this.drag.pan) {
            const [first, last] = this.drag.range;
            const delta = (this.drag.x - this.drag.end) * (last - first) / (this.right - this.left);
            const [low, high] = this.drag.yRange;
            const dy = (this.pixelY(event) - this.drag.y) * (high - low) / (this.bottom - this.top);
            if (dy) this.vertical.set(this.key, [low + dy, high + dy]);
            this.setRange(first + delta, last + delta);
        } else this.draw();
    }

    end(event) {
        if (!this.drag || !this.data) return;
        const {x: start, pan} = this.drag;
        const end = this.pixel(event);
        this.drag = null;
        if (!pan && this.select) {
            const a = this.coordinate(start), b = this.coordinate(end);
            if (Math.abs(end - start) > 4) {
                this.first = null;
                this.select(Math.min(a, b), Math.max(a, b));
            } else if (this.first === null || this.first === undefined) {
                this.first = b;
            } else {
                const first = this.first;
                this.first = null;
                this.select(Math.min(first, b), Math.max(first, b));
            }
        } else if (this.inspect && Math.abs(end - start) <= 4) {
            this.inspect(this.coordinate(end));
        }
        this.draw();
    }

    draw() {
        const {canvas, data} = this;
        if (!data || !canvas.clientWidth || !canvas.clientHeight) return;
        const width = canvas.clientWidth, height = canvas.clientHeight, ratio = devicePixelRatio || 1;
        canvas.width = Math.round(width * ratio);
        canvas.height = Math.round(height * ratio);
        const c = canvas.getContext('2d');
        c.scale(ratio, ratio);
        const style = getComputedStyle(canvas), ink = style.color;
        const color = key => style.getPropertyValue(key).trim() || ink;
        const left = this.left = data.unit ? 37 : 22, right = this.right = width - 1;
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
        for (const {bounds: [a, b], tool} of this.markers) {
            c.strokeStyle = color(intervalColors[tool]);
            c.setLineDash([5, 3]);
            c.beginPath();
            for (const bound of [a, b]) { const x = position(bound); c.moveTo(x, top); c.lineTo(x, bottom); }
            c.stroke();
            c.setLineDash([]);
        }
        if (this.drag && !this.drag.pan) {
            c.fillStyle = color(intervalColors[this.tool]);
            c.globalAlpha = 0.25;
            c.fillRect(Math.min(this.drag.x, this.drag.end), top, Math.abs(this.drag.end - this.drag.x), bottom - top);
            c.globalAlpha = 1;
        }
        if (this.first !== null && this.first !== undefined) {
            c.fillStyle = ink; c.fillRect(position(this.first), top, 1, bottom - top);
        }
        if (Number.isFinite(data.cursor)) {
            c.fillStyle = color('--cursor-color'); c.fillRect(position(data.cursor), top, 1, bottom - top);
        }
        if (Number.isFinite(this.crosshair)) {
            c.fillStyle = color('--crosshair'); c.fillRect(position(this.crosshair), top, 1, bottom - top);
        }
        for (const trace of data.traces) {
            if (this.isHidden(trace)) continue;
            c.strokeStyle = color(this.color(trace));
            c.lineWidth = trace.name === 'Baseline' ? 1.5 : 1;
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
            if (!trace.points) c.stroke();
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
