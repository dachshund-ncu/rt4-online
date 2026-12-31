"use strict";

const assert = require("node:assert/strict");
const {test, before} = require("node:test");
const {readFileSync} = require("node:fs");
const {resolve} = require("node:path");

let clickBound, complete, maxIntervals, setBound;
before(async () => {
    const source = readFileSync(resolve(__dirname, "../src/rt4_online/ssddr/static/review_intervals.js"));
    ({clickBound, complete, maxIntervals, setBound} = await import("data:text/javascript;base64," + source.toString("base64")));
});

const channels = Array.from({length: 4096}, (_, i) => i + 1);

test("clicks fill the first missing side, including Last-only and completely empty rows", () => {
    const rows = [{bounds: [321, null]}, {bounds: [null, 410]}, {bounds: [null, null]}];
    assert.equal(clickBound(rows, 330, channels), 0);
    assert.deepEqual(rows[0], {bounds: [321, 330]});
    assert.equal(clickBound(rows, 400, channels), 1);
    assert.deepEqual(rows[1], {bounds: [400, 410]});
    assert.equal(clickBound(rows, 4096, channels), 2);
    assert.equal(rows.every(complete), false);
    assert.equal(clickBound(rows, 1, channels), 2);
    assert.deepEqual(rows[2], {bounds: [1, 4096]});
    assert.ok(rows.every(complete));
    assert.equal(clickBound(rows, 20, channels), 3);
    assert.equal(rows.length, 4);
});

test("numeric completion consumes the marker, while a snapshot retains the exact press", () => {
    const rows = [];
    clickBound(rows, 321.2, channels);
    const snapshot = structuredClone(rows);
    assert.deepEqual(rows[0].bounds, [321, null]);
    setBound(rows[0], 1, 330);
    assert.deepEqual(rows, [{bounds: [321, 330]}]);
    clickBound(snapshot, 330.9, channels);
    assert.deepEqual(snapshot, [{bounds: [322, 330]}]);
    setBound(rows[0], 0, NaN);
    clickBound(rows, 325, channels);
    assert.deepEqual(rows, [{bounds: [325, 330]}]);
});

test("closed velocity intervals use the native grid and preserve typed precision", () => {
    const axis = [-3.256, -1.89, 0, 0.0012, 1.27];
    const rows = [{bounds: [null, 0.000123456]}];
    clickBound(rows, -1.89, axis);
    clickBound(rows, 0.0012, axis);
    clickBound(rows, -1.89, axis);
    assert.deepEqual(rows, [{bounds: [-1.89, 0.000123456]}, {bounds: [-1.89, 0.0012]}]);
    clickBound(rows, 0.0001, axis);
    clickBound(rows, 0.0011, axis);
    assert.equal(rows.length, 2);
});

test("the 64th row can be completed without admitting a 65th", () => {
    const rows = Array.from({length: maxIntervals}, () => ({bounds: [1, 10]}));
    setBound(rows[63], 1, null);
    clickBound(rows, 4096, channels);
    clickBound(rows, 55, channels);
    assert.equal(rows.length, 64);
    assert.deepEqual(rows[63], {bounds: [1, 4096]});
});
