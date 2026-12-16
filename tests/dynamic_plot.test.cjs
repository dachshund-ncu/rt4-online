"use strict";

const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {resolve} = require("node:path");
const {test} = require("node:test");
const {runInThisContext} = require("node:vm");

const scripts = resolve(__dirname, "../src/rt4_simple_fits_viewer/static/scripts");
const source = ["plot_geometry.js", "dynamic_plot.js"].map(name => readFileSync(resolve(scripts, name), "utf8"));
const {DynamicSpectrum, plotGeometry} = runInThisContext(source.join("\n") + "\n({DynamicSpectrum, plotGeometry})");

function canvas(mjd, grids, samples) {
    const plot = Object.create(DynamicSpectrum.prototype);
    plot.frame = {setDefaults() {}, schedule() {}};
    plot.fallback = () => {};
    plot.contextLost = true;
    plot.canvas2d = {};
    plot.bitmap = {
        createImageData: (w, h) => ({data: new Uint8ClampedArray(w * h * 4)}),
        putImageData: image => { plot.pixels = image.data.slice(); },
    };
    plot.color = {palette: [[0, 0, 0, 0], [1, 255, 255, 255]], bounds: [0, 255]};
    plot.setData({mjd, channel_counts: grids.map(grid => grid.length),
        velocity: Float64Array.from(grids.flat()), amplitude: Float64Array.from(samples.flat())});
    return plot;
}

function viewport(y, scale = 1) {
    const rect = {left: 1.5, right: 97.5, top: 1.5, bottom: 17.5};
    const range = {x: [-8, 88], y};
    return {
        rect, range, scaleX: scale, scaleY: scale, pixelWidth: 100 * scale, pixelHeight: 20 * scale,
        x: plotGeometry.axis(range.x, rect.left, rect.right),
        y: plotGeometry.axis(range.y, rect.bottom, rect.top),
    };
}

// Baseline per-pixel lookup with a grayscale ramp so finite integer samples
// are their own RGB values. Compare descending rows in physical velocity order.
function reference(plot, frame) {
    const {pixelWidth: width, pixelHeight: height, rect} = frame;
    const pixels = new Uint8ClampedArray(width * height * 4);
    for (let x = 0; x < width; x++) {
        const px = (x + 0.5) / frame.scaleX;
        if (px < rect.left || px > rect.right) continue;
        const column = plot.time.at(frame.x.fromPixel(px));
        if (column < 0) continue;
        const {offset, edges} = plot.rows[column];
        const descending = edges[0] > edges.at(-1);
        const physical = descending ? edges.slice().reverse() : edges;
        for (let y = 0; y < height; y++) {
            const py = (y + 0.5) / frame.scaleY;
            if (py < rect.top || py > rect.bottom) continue;
            const channel = plotGeometry.bin(physical, frame.y.fromPixel(py));
            if (channel < 0) continue;
            const value = plot.data.amplitude[offset + (descending ? edges.length - 2 - channel : channel)];
            if (Number.isFinite(value)) pixels.set([value, value, value, 255], (y * width + x) * 4);
        }
    }
    return pixels;
}

test("Canvas matches independent pixel lookups across native grids, ties, holes and masked gaps", () => {
    const plot = canvas([0, 10, 10, 60, 80],
        [[-4, -2, 0, 2, 4], [6, 2, 0, -4], [0, 1], [1], [-1, 0, 2, 6]],
        [[1, 2, NaN, 4, 5], [6, 7, 8, 9], [10, 11], [12], [13, Infinity, 15, 16]]);
    for (const scale of [1, 1.25, 2]) {
        for (const bounds of [[-8, 8], [8, -8], [-1.125, 1.5], [30, 60]]) {
            const frame = viewport(bounds, scale);
            for (const mask of [true, false]) {
                plot.setGapMask(mask);
                plot.drawBitmap(frame, plot.pixelBins(frame));
                assert.deepEqual(plot.pixels, reference(plot, frame));
            }
        }
    }
});

test("shared grids and unsafe rows retain the per-pixel result", () => {
    for (const grid of [[1, 3, 5], [5, 3, 1], [0, 0, 0], [0, 2, 1, -1, 4, 8], [0, NaN, 3]]) {
        const values = grid.map((_, i) => i + 1);
        for (const other of [grid, [-2, 0]]) {
            const plot = canvas([0, 10], [grid, other], [values, other.map(() => 20)]);
            const frame = viewport([-8, 8]);
            plot.drawBitmap(frame, plot.pixelBins(frame));
            assert.deepEqual(plot.pixels, reference(plot, frame));
        }
    }
});

test("native raster maps each clipped Y once per viewport and searches once per covered run", () => {
    const plot = canvas([0, 10, 60], [[-5, 1, 4], [4, 2, 0], [40, 50]], [[1, 2, 3], [4, 5, 6], [7, 8]]);
    const frame = viewport([-8, 8]);
    const bin = plotGeometry.bin, fromPixel = frame.y.fromPixel;
    let searches = 0, projections = 0;
    plotGeometry.bin = (...args) => { searches++; return bin(...args); };
    frame.y.fromPixel = point => { projections++; return fromPixel(point); };
    try {
        for (let pass = 1; pass <= 2; pass++) {
            plot.drawBitmap(frame, plot.pixelBins(frame));
            assert.equal(projections, 17);
            assert.equal(searches, 2 * pass);
        }
        const next = viewport([0, 2]);
        plot.drawBitmap(next, plot.pixelBins(next));
        assert.equal(searches, 6);
    } finally {
        plotGeometry.bin = bin;
    }
});
