"use strict";

const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {resolve} = require("node:path");
const {test} = require("node:test");
const {runInThisContext} = require("node:vm");

const scripts = resolve(__dirname, "../src/rt4_online/static/scripts");
const source = ["plot_geometry", "line_plot"].map(name => readFileSync(resolve(scripts, name + ".js"), "utf8"));
const {LinePlot, traceWindow} = runInThisContext(source.join("\n") + "\n({LinePlot, traceWindow})");

function plotWith(...traces) {
    return Object.assign(Object.create(LinePlot.prototype), {traces, hidden: new Set()});
}

for (const light of [false, true]) {
    const view = light ? "Light Curve" : "Single Spectrum";
    const origin = light ? 59434.123456789 : -4.123456789;
    const narrow = {
        id: "narrow",
        x: Float64Array.from([0, 0.000001, 3, 10], offset => origin + offset),
        y: Float64Array.of(NaN, 0, 5, Infinity),
        error: light ? Float64Array.of(1000, NaN, 1, 1000) : null,
    };
    const wide = {
        id: "wide", x: light ? [origin - 10, origin + 20] : [origin + 20, origin - 10],
        y: [-100, 500],
    };

    test(view + " fits full visible native coverage, including masked edges and finite error bars", () => {
        const plot = plotWith(wide, narrow);
        plot.selectedTrace = wide.id;
        plot.frame = {range: {x: [origin, origin + 1], y: [-1, 1]}};
        const both = plot.visibleRanges();
        assert.deepEqual(both, {x: [origin - 10 - 1.05, origin + 20 + 1.05], y: [-130, 530]});
        plot.hidden.add(wide.id);
        const top = light ? 6 : 5;
        assert.deepEqual(plot.visibleRanges(), {
            x: [origin - 0.35, origin + 10 + 0.35], y: [-0.05 * top, top + 0.05 * top],
        });
        plot.hidden.add(narrow.id);
        assert.deepEqual(plot.visibleRanges(), {x: null, y: null});
        plot.hidden.clear();
        assert.deepEqual(plot.visibleRanges(), both);
        assert.deepEqual(plot.frame.range, {x: [origin, origin + 1], y: [-1, 1]});
    });

    test(view + " handles constant, coincident and missing samples", () => {
        const trace = {id: "only", x: [origin, origin, origin], y: [NaN, -Infinity, Infinity]};
        const plot = plotWith(trace);
        assert.equal(plot.visibleRanges().y, null);
        trace.y = [0, NaN, 0];
        assert.deepEqual(plot.visibleRanges(), {x: [origin - 0.5, origin + 0.5], y: [-0.5, 0.5]});
        trace.y = [-10, -10, -10];
        assert.deepEqual(plot.visibleRanges().y, [-10.5, -9.5]);
        trace.x = [NaN, origin, Infinity];
        trace.y = [-1e6, 0, 1e6];
        assert.deepEqual(plot.visibleRanges(), {x: [origin - 0.5, origin + 0.5], y: [-0.5, 0.5]});
    });
}

test("descending native spectra draw and hit-test the same samples through zoom", () => {
    const trace = {x: [15, 8, 3, 2, -7, -21], y: [1, 1, 2, 1, 1, 1]};
    const plot = plotWith(trace);
    assert.deepEqual(plot.visibleRanges().x, [-22.26, 16.26]);
    assert.deepEqual(traceWindow(trace.x, 2, 8), [1, 4]);
    assert.deepEqual(traceWindow(trace.x, 2, 8, 1), [0, 5]);
    plot.frame = {inside: () => true, x: {fromPixel: p => p / 10, toPixel: x => 10 * x}, y: {toPixel: y => y}};
    assert.equal(plot.nearest({x: 30, y: 2}).index, 2);
});

test("collected light curves fit full MJD, signed flux and uncertainties outside zoom", () => {
    const p = plotWith(
        {id: "A", x: [58000, 58001, 58002], y: [1, 2, 3]},
        {id: "B", x: [57000, 59000], y: [-100, 200]},
        {id: "C", x: [56000, 60000], y: [-10000, 10000]},
    );
    p.options = {fitValidPairs: true};
    p.hidden.add("C");
    p.frame = {range: {x: [58000, 58002], y: [1, 3]}};
    assert.deepEqual(p.visibleRanges(), {x: [56930, 59070], y: [-115, 215]});
    p.hidden.clear();
    assert.deepEqual(p.frame.range, {x: [58000, 58002], y: [1, 3]});
    assert.deepEqual(p.visibleRanges(), {x: [55860, 60140], y: [-11000, 11000]});
    p.traces[2].error = [10, 30];
    assert.deepEqual(p.visibleRanges().y, [-11012, 11032]);
    p.traces = [{x: [0, 58000, 58000, Infinity], y: [NaN, -10, -10, 500], error: [99, NaN, 2, 99]}];
    assert.deepEqual(p.visibleRanges(), {x: [57999.5, 58000.5], y: [-12.2, -7.8]});
});

test("collected disjoint native spectra retain descending samples after removal", () => {
    const b = {id: "B", x: [2, 1, 0, -1, -2], y: [-10, 4, 8, 3, 2]};
    const p = plotWith({id: "A", x: [-8, -7, -6, -5], y: [1, 2, 3, 4]}, b,
        {id: "C", x: [10, 10.1, 10.2], y: [100, 200, 300]});
    p.options = {fitValidPairs: true};
    p.hidden.add("C");
    assert.deepEqual(p.visibleRanges(), {x: [-8.35, 2.35], y: [-10.9, 8.9]});
    p.traces.shift();
    assert.deepEqual(p.visibleRanges(), {x: [-2.14, 2.14], y: [-10.9, 8.9]});
    assert.deepEqual(b.x, [2, 1, 0, -1, -2]);
    assert.deepEqual(b.y, [-10, 4, 8, 3, 2]);
    p.traces = [{x: [-1, 2, 30], y: [NaN, -10, Infinity]}];
    assert.deepEqual(p.visibleRanges(), {x: [1.5, 2.5], y: [-10.5, -9.5]});
    p.traces[0].y[1] = NaN;
    assert.deepEqual(p.visibleRanges(), {x: null, y: null});
});

test("connected traces and markers leave consecutive missing epochs blank", () => {
    const trace = {id: "centroid", x: [1,2,3,4,5,6,7,8], y: [NaN,1,0,NaN,NaN,2,3,NaN],
        connected: true, points: true};
    const lines = [], markers = [];
    const ink = {beginPath() {}, stroke() {}, fill() {}, moveTo() {},
        lineTo(x) { lines.push(x); }, arc(x) { markers.push(x); }};
    const axis = {toPixel: x => x};
    const frame = {ink, x: axis, y: axis, range: {x: [1,8]}};
    plotWith(trace).drawTrace(frame, trace);
    assert.deepEqual(lines, [3,7]);
    assert.deepEqual(markers, [2,3,6,7]);
    trace.y.fill(NaN);
    plotWith(trace).drawTrace(frame, trace);
    assert.equal(markers.length, 4);
    assert.equal(lines.length, 2);
});
