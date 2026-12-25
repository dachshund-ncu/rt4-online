"use strict";

// Keep native channel order intact. Only the raster walk needs increasing edges.
function rasterEdges(edges) {
    const ascending = edges[0] < edges.at(-1);
    if (!Number.isFinite(edges[0])) return null;
    for (let i = 1; i < edges.length; i++) {
        if (!Number.isFinite(edges[i]) || (ascending ? edges[i] <= edges[i - 1] : edges[i] >= edges[i - 1])) return null;
    }
    return ascending ? edges : edges.slice().reverse();
}

class DynamicSpectrum {
    constructor(node, options) {
        this.options = options;
        this.frame = new PlotFrame(node, {
            right: 83, grid: false, middlePan: true,
            paint: frame => this.paint(frame),
            overlay: (frame, ink) => this.drawSelection(frame, ink),
            hover: point => this.hover(point),
            click: point => this.select(point),
            context: (point, event) => {
                const cell = this.hit(point);
                if (cell) options.context?.(event);
            },
            change: options.change,
            error: options.error,
        });
        this.graphics = this.frame.layer("plot-graphics");
        node.prepend(this.graphics);
        this.scratch = {};
        const signal = this.frame.abort.signal;
        this.graphics.addEventListener("webglcontextlost", event => {
            event.preventDefault();
            this.contextLost = true;
            this.fallback("WebGL context lost");
            this.frame.schedule();
        }, {signal});
        this.graphics.addEventListener("webglcontextrestored", () => {
            this.contextLost = false;
            this.initializeGraphics();
            this.frame.schedule();
        }, {signal});
        this.initializeGraphics();
    }

    initializeGraphics() {
        try {
            if (this.data && !this.rectangular) return;
            this.gpu = new HeatmapGL(this.graphics, this.options.tileLimit);
            this.upload();
            this.frame.node.dataset.graphics = "webgl2";
            this.fallbackReason = null;
            this.graphics.hidden = false;
            this.canvas2d?.remove();
            this.canvas2d = this.bitmap = this.image = null;
        } catch (error) {
            this.fallback(error.message);
        }
    }

    upload() {
        if (!this.data) return;
        const {amplitude} = this.data;
        const rowMajor = new amplitude.constructor(amplitude.length);
        for (let column = 0; column < this.x.length; column++) {
            for (let channel = 0; channel < this.y.length; channel++) {
                rowMajor[channel * this.x.length + column] = amplitude[this.rows[column].offset + channel];
            }
        }
        this.gpu.load(rowMajor, this.x.length, this.y.length);
    }

    fallback(reason) {
        this.gpu?.dispose();
        this.gpu = null;
        this.graphics.hidden = true;
        this.frame.node.dataset.graphics = "canvas2d";
        this.fallbackReason = reason;
        if (this.canvas2d) return;
        this.canvas2d = this.frame.layer("plot-graphics");
        this.frame.node.prepend(this.canvas2d);
        this.bitmap = this.canvas2d.getContext("2d");
        if (!this.bitmap) throw new Error("Graphics are unavailable. Enable browser graphics and reload the workspace.");
    }

    setData(data, labels) {
        this.data = data;
        this.x = data.mjd;
        this.time = plotGeometry.temporalCoverage(this.x, 30);
        this.xEdges = this.time.edges;
        let offset = 0;
        let minimum = Infinity;
        let maximum = -Infinity;
        this.rows = data.channel_counts.map(count => {
            const centers = data.velocity.subarray(offset, offset + count);
            const edges = plotGeometry.edges(centers);
            const row = {centers, edges, offset, ordered: rasterEdges(edges)};
            offset += count;
            minimum = Math.min(minimum, (row.ordered ?? edges)[0]);
            maximum = Math.max(maximum, (row.ordered ?? edges).at(-1));
            return row;
        });
        this.y = this.rows[0].centers;
        this.yEdges = this.rows[0].edges;
        this.rectangular = this.time.centers.length === this.x.length && this.rows.every(({centers}) =>
            centers.length === this.y.length && centers.every((center, index) => center === this.y[index]));
        this.lookup = null;
        this.statistics = null;
        if (!this.rectangular) {
            this.fallback("Native velocity grids or shared epochs");
        } else if (this.gpu) {
            try {
                this.upload();
            } catch (error) {
                this.fallback(error.message);
            }
        } else if (!this.contextLost && this.graphics.getContext("webgl2")) {
            this.initializeGraphics();
        }
        this.frame.setDefaults({x: [this.xEdges[0], this.xEdges.at(-1)], y: [minimum, maximum]}, labels);
    }

    setPolarization(data) {
        this.data = data;
        if (this.gpu) {
            try {
                this.upload();
            } catch (error) {
                this.fallback(error.message);
            }
        }
    }

    setGapMask(enabled) {
        this.time = plotGeometry.temporalCoverage(this.x, enabled ? 30 : Infinity);
        this.lookup = null;
        this.frame.schedule();
    }

    region() {
        const {x, y} = this.frame.range;
        const times = plotGeometry.visibleBins(this.xEdges, x);
        const rows = [];
        if (times) {
            for (let epoch = times[0]; epoch <= times[1]; epoch++) {
                if (this.time.upper[epoch] <= x[0] || this.time.lower[epoch] >= x[1]) continue;
                const column = this.time.representatives[epoch];
                const channels = plotGeometry.visibleBins(this.rows[column].edges, y);
                if (channels) rows.push([column, ...channels]);
            }
        }
        return rows.length ? {
            rows, columns: [rows[0][0], rows.at(-1)[0]], channels: rows[0].slice(1),
        } : null;
    }

    normalize(palette, logarithmic) {
        const region = this.region();
        const key = region?.rows.join(":") ?? null;
        // Retain at most four scalar summaries for one set of visible bins.
        if (this.statistics?.key !== key) this.statistics = {key, byPol: new Map()};
        const {byPol} = this.statistics;
        const pol = this.data.polarization;
        if (!byPol.has(pol)) byPol.set(pol, this.colorStatistics(region?.rows));
        this.color = {
            bounds: dynamicColorScale.bounds(byPol.get(pol), logarithmic),
            palette: dynamicColorScale.palettes[palette], logarithmic,
        };
        this.frame.schedule();
    }

    colorStatistics(rows, scratch = this.scratch) {
        if (!rows?.length) return null;
        let size = 0, count = 0, noise = 0;
        for (const [column, first, last] of rows) {
            size += last - first + 1;
            const rms = this.data.color_rms[column];
            if (Number.isFinite(rms) && rms >= 0) noise += (rms - noise) / ++count;
        }
        return dynamicColorScale.sampleStatistics(this.data.amplitude, size, noise, scratch, collect => {
            for (const [column, first, last] of rows) {
                const offset = this.rows[column].offset;
                for (let index = offset + first; index <= offset + last; index++) collect(this.data.amplitude[index]);
            }
        });
    }

    setSelection(column, channel) {
        this.selection = {column, channel};
        this.frame.schedule(false);
    }

    hit(point) {
        const frame = this.frame;
        if (!this.data || !frame.inside(point)) return null;
        const column = this.time.at(frame.x.fromPixel(point.x));
        if (column < 0) return null;
        const channel = plotGeometry.bin(this.rows[column].edges, frame.y.fromPixel(point.y));
        const cell = {column, channel};
        return channel >= 0 && Number.isFinite(this.sample(cell)) ? cell : null;
    }

    sample({column, channel}) {
        return this.data.amplitude[this.rows[column].offset + channel];
    }

    select(point) {
        const cell = this.hit(point);
        if (cell) this.options.click?.(cell);
    }

    hover(point) {
        const cell = this.hit(point);
        if (!cell) return null;
        const value = this.sample(cell);
        return Number.isFinite(value) ? [
            `Time: ${this.data.mjd[cell.column]} MJD UTC`,
            `Velocity: ${this.rows[cell.column].centers[cell.channel].toFixed(6)} km/s`,
            `Intensity: ${value}`,
        ] : null;
    }

    selectionGeometry() {
        const {column, channel} = this.selection ?? {};
        const {x, y} = this.frame;
        const row = this.rows?.[column];
        if (!x || !row || !Number.isInteger(channel) || channel < 0 || channel >= row.centers.length) return null;
        const time = this.x[column];
        const epoch = plotGeometry.boundary(this.time.centers, time);
        return {
            x: x.toPixel(time), y: y.toPixel(row.centers[channel]),
            left: x.toPixel(this.time.lower[epoch]), right: x.toPixel(this.time.upper[epoch]),
            top: y.toPixel(row.edges[channel + 1]), bottom: y.toPixel(row.edges[channel]),
            representative: this.time.representatives[epoch] === column,
        };
    }

    drawSelection(frame, ctx) {
        const selected = this.selectionGeometry();
        if (!selected) return;
        const {x, y, left, right, top, bottom} = selected;
        const plot = frame.rect;
        for (const [color, width] of [["#111", 3.5], ["#fff", 1.5]]) {
            ctx.strokeStyle = color;
            ctx.lineWidth = width;
            ctx.beginPath();
            ctx.moveTo(x, plot.top);
            ctx.lineTo(x, plot.bottom);
            ctx.moveTo(plot.left, y);
            ctx.lineTo(plot.right, y);
            if (selected.representative) ctx.rect(left, top, right - left, bottom - top);
            ctx.stroke();
        }
    }

    pixelBins(frame) {
        const {pixelWidth, pixelHeight, scaleX, scaleY, rect, range} = frame;
        const key = [pixelWidth, pixelHeight, scaleX, scaleY, ...Object.values(rect), ...range.x, ...range.y].join(",");
        if (this.lookup?.key === key) return this.lookup;
        const x = new Int32Array(pixelWidth);
        const y = new Int32Array(pixelHeight).fill(-1);
        const velocity = this.gpu ? null : new Float64Array(pixelHeight);
        for (let i = 0; i < x.length; i++) {
            const point = (i + 0.5) / scaleX;
            x[i] = point < rect.left || point > rect.right ? -1 : this.time.at(frame.x.fromPixel(point));
        }
        // Bottom to top, in the same pixel order as the shared WebGL lookup.
        let first = pixelHeight, end = 0;
        for (let i = 0; i < y.length; i++) {
            const point = (y.length - i - 0.5) / scaleY;
            if (point < rect.top || point > rect.bottom) continue;
            first = Math.min(first, i);
            end = i + 1;
            const value = frame.y.fromPixel(point);
            if (velocity) velocity[i] = value;
            else y[i] = plotGeometry.bin(this.yEdges, value);
        }
        this.lookup = {x, y, key, velocity, first, end};
        // Shared grids need one mapping per viewport. Mixed grids reuse y
        // as scratch for each visible run without caching a full matrix.
        if (velocity && this.rectangular) this.mapChannels(this.rows[0], this.lookup);
        return this.lookup;
    }

    mapChannels({edges, ordered}, {velocity, y, first, end}) {
        if (!ordered) {
            for (let i = first; i < end; i++) y[i] = plotGeometry.bin(edges, velocity[i]);
            return;
        }
        const last = ordered.length - 2;
        let channel = -1;
        for (let i = first; i < end; i++) {
            const value = velocity[i];
            if (!(value >= ordered[0] && value <= ordered[last + 1])) {
                y[i] = -1;
                continue;
            }
            // Start at the first covered pixel. Interior ties go to the
            // higher velocity bin, and the final outer edge stays inclusive.
            if (channel < 0) channel = plotGeometry.bin(ordered, value);
            while (channel < last && value >= ordered[channel + 1]) channel++;
            while (channel > 0 && value < ordered[channel]) channel--;
            y[i] = ordered === edges ? channel : last - channel;
        }
    }

    paint(frame) {
        if (!this.color || !this.data) return;
        const bins = this.pixelBins(frame);
        if (this.gpu) {
            try {
                this.gpu.draw(frame, bins, this.xEdges, this.yEdges, this.region(), this.color);
            } catch (error) {
                this.fallback(error.message);
            }
        }
        if (!this.gpu) this.drawBitmap(frame, bins);
        this.drawColorbar(frame);
    }

    drawBitmap(frame, bins) {
        const {pixelWidth: width, pixelHeight: height} = frame;
        const canvas = this.canvas2d;
        if (canvas.width !== width || canvas.height !== height || !this.image) {
            canvas.width = width;
            canvas.height = height;
            this.image = this.bitmap.createImageData(width, height);
        }
        const {data} = this.image;
        data.fill(0);
        const {palette, logarithmic, bounds} = this.color;
        const [low, high] = logarithmic ? bounds.map(Math.log) : bounds;
        for (let start = 0, end; start < width; start = end) {
            const column = bins.x[start];
            end = start + 1;
            while (end < width && bins.x[end] === column) end++;
            if (column < 0) continue;
            const row = this.rows[column];
            if (!this.rectangular) this.mapChannels(row, bins);
            for (let y = height - bins.end; y < height - bins.first; y++) {
                const channel = bins.y[height - 1 - y];
                if (channel < 0) continue;
                let value = this.data.amplitude[row.offset + channel];
                if (!Number.isFinite(value)) continue;
                if (logarithmic) value = value > 0 ? Math.log(value) : -Infinity;
                const fraction = Math.max(0, Math.min(1, (value - low) / (high - low)));
                let index = 1;
                while (index < palette.length - 1 && fraction > palette[index][0]) index++;
                const left = palette[index - 1];
                const right = palette[index];
                const t = (fraction - left[0]) / (right[0] - left[0]);
                const red = left[1] + t * (right[1] - left[1]);
                const green = left[2] + t * (right[2] - left[2]);
                const blue = left[3] + t * (right[3] - left[3]);
                for (let x = start; x < end; x++) {
                    const offset = (y * width + x) * 4;
                    data[offset] = red;
                    data[offset + 1] = green;
                    data[offset + 2] = blue;
                    data[offset + 3] = 255;
                }
            }
        }
        this.bitmap.putImageData(this.image, 0, 0);
    }

    drawColorbar(frame) {
        const {ink: ctx, rect: {top, bottom, right}} = frame;
        const {palette, logarithmic, bounds} = this.color;
        const x = right + 8;
        const width = 11;
        const gradient = ctx.createLinearGradient(x, bottom, x, top);
        for (const [stop, r, g, b] of palette) gradient.addColorStop(stop, `rgb(${r},${g},${b})`);
        ctx.fillStyle = gradient;
        ctx.fillRect(x, top, width, bottom - top);
        const [low, high] = logarithmic ? bounds.map(Math.log10) : bounds;
        const axis = plotGeometry.axis([low, high], bottom, top);
        const count = Math.max(2, Math.floor((bottom - top) / 42));
        let {values, step} = plotGeometry.ticks([low, high], count, logarithmic ? 1 : 0);
        if (values.length < 2) {
            values = [low, (low + high) / 2, high];
            step = (high - low) / 2;
        }
        ctx.textAlign = "left";
        ctx.textBaseline = "middle";
        ctx.fillStyle = frame.colors.foreground;
        for (const value of values) {
            const label = logarithmic ? Number((10 ** value).toPrecision(6)).toString() : plotGeometry.label(value, step);
            ctx.fillText(label, x + width + 4, axis.toPixel(value), 43);
        }
        ctx.save();
        ctx.textAlign = "center";
        ctx.translate(frame.width - 6, (top + bottom) / 2);
        ctx.rotate(-Math.PI / 2);
        ctx.fillText(this.options.amplitudeLabel(this.data), 0, 0, bottom - top);
        ctx.restore();
    }

    dispose() {
        const gl = this.gpu?.gl ?? this.graphics.getContext("webgl2");
        this.frame.dispose();
        this.gpu?.dispose();
        // Release the backing surfaces even when a detached canvas is retained by the driver.
        this.graphics.width = this.graphics.height = 1;
        if (this.canvas2d) this.canvas2d.width = this.canvas2d.height = 1;
        gl?.getExtension("WEBGL_lose_context")?.loseContext();
        this.data = this.image = this.lookup = this.statistics = this.scratch = this.gpu = null;
        this.rows = this.time = this.x = this.y = this.xEdges = this.yEdges = null;
    }
}
