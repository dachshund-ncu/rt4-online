"use strict";

function traceWindow(x, low, high, margin = 0) {
    const descending = x[0] > x.at(-1);
    const first = plotGeometry.boundary(x, descending ? high : low, false, descending);
    const end = plotGeometry.boundary(x, descending ? low : high, true, descending);
    return [Math.max(0, first - margin), Math.min(x.length, end + margin)];
}

class LinePlot {
    constructor(node, options = {}) {
        this.options = options;
        this.traces = [];
        this.hidden = options.hidden ?? new Set();
        this.selectedTrace = null;
        this.frame = new PlotFrame(node, {
            externalTitle: Boolean(options.caption),
            axisFont: options.axisFont,
            download: options.download,
            headerHeight: (width, height) => options.caption
                ? (this.caption = options.caption(this, width, height)).height
                : this.legendHeight(width, height),
            paint: frame => this.paint(frame),
            overlay: (frame, ink) => {
                this.drawMarker(frame, ink);
                options.overlay?.(frame, ink);
            },
            hover: point => this.hover(point),
            click: point => {
                if (options.clickX) {
                    if (this.frame.inside(point)) options.clickX(this.frame.axis("x").fromPixel(point.x));
                    return;
                }
                const match = this.nearest(point);
                if (match) this.options.click?.(match.index);
            },
            change: options.change,
            middlePan: options.middlePan,
            resetRanges: options.resetRanges,
            error: options.error,
        });
    }

    setData(traces, labels, showLegend, selection, fitIndices = null) {
        this.setTraces(traces, labels, showLegend);
        this.selection = selection;
        this.fit(fitIndices);
    }

    setTraces(traces, labels, showLegend) {
        this.traces = traces;
        this.showLegend = showLegend;
        this.frame.labels = labels;
        this.frame.schedule();
    }

    visibleRanges(fitIndices = null) {
        let xMin = Infinity, xMax = -Infinity, yMin = Infinity, yMax = -Infinity;
        for (const trace of this.traces) {
            if (this.hidden.has(trace.id)) continue;
            const {x, y, error} = trace;
            const [first, last] = fitIndices ?? this.selection?.indices ?? [0, y.length - 1];
            for (let i = 0; i < x.length; i++) {
                if (!Number.isFinite(x[i])) continue;
                // Linked previews keep masked edge coverage. Collected plots fit plottable pairs.
                if (this.options?.fitValidPairs && !Number.isFinite(y[i])) continue;
                xMin = Math.min(xMin, x[i]);
                xMax = Math.max(xMax, x[i]);
                if (i < first || i > last || !Number.isFinite(y[i])) continue;
                if (trace.interval?.visible(i)) {
                    yMin = Math.min(yMin, trace.interval.lower[i]);
                    yMax = Math.max(yMax, trace.interval.upper[i]);
                }
                const spread = Number.isFinite(error?.[i]) && error[i] >= 0 ? error[i] : 0;
                yMin = Math.min(yMin, Math.max(-Number.MAX_VALUE, y[i] - spread));
                yMax = Math.max(yMax, Math.min(Number.MAX_VALUE, y[i] + spread));
            }
        }
        return {
            x: Number.isFinite(xMin) && Number.isFinite(xMax)
                ? plotGeometry.expand([xMin, xMax], xMin === xMax ? 0 : 0.035) : null,
            y: Number.isFinite(yMin) ? plotGeometry.expand([yMin, yMax]) : null,
        };
    }

    fit(fitIndices = null) {
        const {x, y} = this.visibleRanges(fitIndices);
        this.frame.limits.x = this.selection?.range;
        this.frame.setDefaults({x: this.selection?.range ?? x ?? [0, 1], y: y ?? [0, 1]}, this.frame.labels);
    }

    setMarker(marker) {
        this.marker = marker;
        this.frame.schedule(false);
    }

    setConnected(connected) {
        for (const trace of this.traces) trace.connected = connected;
        this.frame.schedule();
    }

    legendHeight(width, height) {
        this.legend = [];
        this.legendOverflow = 0;
        if (!this.showLegend || !this.traces.length) return 32;
        const ctx = this.frame.ink;
        ctx.font = "11px system-ui, sans-serif";
        const maxWidth = Math.max(50, width - 34);
        const maxRows = Math.max(1, Math.floor((height / 3 - 32) / 20));
        let x = 10;
        let row = 0;
        for (const trace of this.traces) {
            const boxWidth = Math.min(maxWidth, ctx.measureText(trace.name).width + 30);
            if (x + boxWidth > width - 10) {
                row++;
                x = 10;
            }
            if (row === maxRows) break;
            const right = x + boxWidth;
            this.legend.push({trace, x, y: 41 + row * 20, right});
            x = right + 8;
        }
        this.legendOverflow = this.traces.length - this.legend.length;
        return 32 + Math.min(row + 1, maxRows) * 20;
    }

    paint(frame) {
        const ctx = frame.ink;
        frame.clip(ctx);
        for (const trace of this.traces) {
            if (!this.hidden.has(trace.id)) this.drawTrace(frame, trace);
        }
        ctx.restore();
        if (this.caption) return this.caption.paint(ctx, frame.colors.foreground);
        ctx.font = "11px system-ui, sans-serif";
        ctx.textAlign = "left";
        ctx.textBaseline = "middle";
        for (const {x, y, right, trace} of this.legend) {
            ctx.globalAlpha = this.hidden.has(trace.id) ? 0.45 : 1;
            ctx.strokeStyle = ctx.fillStyle = trace.color;
            ctx.lineWidth = 1.5;
            ctx.beginPath();
            if (trace.connected) {
                ctx.moveTo(x, y);
                ctx.lineTo(x + 19, y);
                ctx.stroke();
            }
            if (trace.points) {
                ctx.beginPath();
                ctx.arc(x + 9.5, y, 3, 0, Math.PI * 2);
                ctx.fill();
            }
            ctx.fillStyle = frame.colors.foreground;
            const available = right - x - 24;
            let label = trace.name;
            if (ctx.measureText(label).width > available) {
                const characters = Array.from(label);
                do {
                    characters.pop();
                    label = characters.join("") + "…";
                } while (characters.length && ctx.measureText(label).width > available);
            }
            ctx.fillText(label, x + 24, y);
        }
        ctx.globalAlpha = 1;
        if (this.legendOverflow) {
            ctx.fillStyle = frame.colors.muted;
            ctx.fillText(`+${this.legendOverflow} curves`, 6, 12);
        }
    }

    drawTrace(frame, {id, x, y, error, interval, color, connected, points}) {
        const ctx = frame.ink;
        const emphasized = id === this.selectedTrace;
        const [first, end] = traceWindow(x, ...frame.range.x, connected ? 1 : 0);
        const xPixel = frame.x.toPixel;
        const yPixel = frame.y.toPixel;
        ctx.strokeStyle = ctx.fillStyle = color;
        if (connected) {
            ctx.lineWidth = emphasized ? 2.5 : 1.5;
            ctx.beginPath();
            let started = false;
            for (let i = first; i < end; i++) {
                if (!Number.isFinite(y[i])) {
                    started = false;
                    continue;
                }
                if (started) ctx.lineTo(xPixel(x[i]), yPixel(y[i]));
                else ctx.moveTo(xPixel(x[i]), yPixel(y[i]));
                started = true;
            }
            ctx.stroke();
        }
        if (error || interval) {
            ctx.save();
            ctx.globalAlpha = frame.errorOpacity;
            ctx.lineWidth = 1;
            ctx.beginPath();
            for (let i = first; i < end; i++) {
                if (!Number.isFinite(y[i]) || !(interval ? interval.visible(i) : Number.isFinite(error[i]))) continue;
                const px = xPixel(x[i]);
                const top = yPixel(interval ? interval.upper[i] : y[i] + error[i]);
                const bottom = yPixel(interval ? interval.lower[i] : y[i] - error[i]);
                ctx.moveTo(px - 3, top);
                ctx.lineTo(px + 3, top);
                ctx.moveTo(px, top);
                ctx.lineTo(px, bottom);
                ctx.moveTo(px - 3, bottom);
                ctx.lineTo(px + 3, bottom);
            }
            ctx.stroke();
            ctx.restore();
        }
        if (points) {
            const radius = emphasized ? 4 : 3;
            ctx.beginPath();
            for (let i = first; i < end; i++) {
                if (!Number.isFinite(y[i])) continue;
                const px = xPixel(x[i]);
                const py = yPixel(y[i]);
                ctx.moveTo(px + radius, py);
                ctx.arc(px, py, radius, 0, Math.PI * 2);
            }
            ctx.fill();
        }
    }

    drawMarker(frame, ctx) {
        if (!this.marker) return;
        const {x, y} = this.marker;
        if (!Number.isFinite(x) || !Number.isFinite(y)) return;
        ctx.fillStyle = "#ff53ac";
        ctx.strokeStyle = "#641239";
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.arc(frame.x.toPixel(x), frame.y.toPixel(y), 5.5, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
    }

    nearest(point) {
        const frame = this.frame;
        if (!frame.inside(point)) return null;
        let nearest = null;
        let best = 100;
        for (const trace of this.traces) {
            if (this.hidden.has(trace.id)) continue;
            const [first, end] = traceWindow(trace.x, frame.x.fromPixel(point.x - 10), frame.x.fromPixel(point.x + 10));
            for (let i = first; i < end; i++) {
                if (!Number.isFinite(trace.y[i])) continue;
                const dx = frame.x.toPixel(trace.x[i]) - point.x;
                const dy = frame.y.toPixel(trace.y[i]) - point.y;
                const distance = dx * dx + dy * dy;
                if (distance < best) {
                    best = distance;
                    nearest = {trace, index: i};
                }
            }
        }
        return nearest;
    }

    hover(point) {
        const match = this.nearest(point);
        if (!match) return null;
        const {trace, index} = match;
        return [
            trace.detail ? numberedCurve(trace.id, trace.detail) : trace.name,
            trace.xLabel ? `${trace.xLabel}: ${trace.x[index]}` :
                trace.mjd ? `Time: ${trace.mjd[index]} MJD UTC` : `Velocity: ${trace.x[index]} km/s`,
            ...(trace.interval ? [trace.interval.tip(index)] : []),
            ...(trace.sampleDetails ? [trace.sampleDetails(index)] : []),
            `${trace.valueLabel ?? "Intensity"}: ${trace.y[index]}`,
            ...(Number.isFinite(trace.error?.[index]) ? [`${trace.errorLabel ?? "RMS"}: ${trace.error[index]}`] : []),
        ];
    }

    dispose() {
        this.frame.dispose();
        this.traces = [];
        this.legend = [];
        this.marker = null;
    }
}
