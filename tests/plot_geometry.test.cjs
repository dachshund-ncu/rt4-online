"use strict";

const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {resolve} = require("node:path");
const {test} = require("node:test");
const {runInThisContext} = require("node:vm");

const source = resolve(__dirname, "../src/rt4_online/static/scripts/plot_geometry.js");
const geometry = runInThisContext(readFileSync(source, "utf8") + "\nplotGeometry");

test("projects zoomed UTC MJD and reversed screen velocity in double precision", () => {
    const mjd = 59700.123456789;
    const x = geometry.axis([mjd, mjd + 0.00001], 73, 600);
    const y = geometry.axis([-7, 11], 350, 16);
    const sample = mjd + 0.000001;
    assert.equal(x.fromPixel(x.toPixel(sample)), sample);
    assert.ok(x.toPixel(sample) > 73 && x.toPixel(sample) < 600);
    assert.equal(y.toPixel(-7), 350);
    assert.equal(y.toPixel(11), 16);
    assert.ok(Math.abs(y.fromPixel(y.toPixel(8.125)) - 8.125) < 1e-12);
});

test("hits irregular cells and counts only bins overlapping the viewport", () => {
    const edges = geometry.edges([59000, 59002, 59010]);
    assert.deepEqual([...edges], [58999, 59001, 59006, 59014]);
    assert.equal(geometry.bin(edges, 58999), 0);
    assert.equal(geometry.bin(edges, 59001), 1);
    assert.equal(geometry.bin(edges, 59014), 2);
    assert.equal(geometry.bin(edges, 59014.001), -1);
    assert.deepEqual(geometry.visibleBins(edges, [59001, 59006]), [1, 1]);
    assert.deepEqual(geometry.visibleBins(edges, [59001, 59006.1]), [1, 2]);
    assert.equal(geometry.visibleBins(edges, [58000, 58999]), null);
    assert.deepEqual([...geometry.edges([59200])], [59199.5, 59200.5]);
    assert.deepEqual([...geometry.edges([1, 2, 3])], [0.5, 1.5, 2.5, 3.5]);
});

test("pan and zoom respect explicit bounds while ticks remain in the viewport", () => {
    assert.deepEqual(geometry.fitRange([-2, 1], [0, 5]), [0, 3]);
    assert.deepEqual(geometry.fitRange([3, 7], [0, 5]), [1, 5]);
    assert.deepEqual(geometry.fitRange([-9, 7], [0, 5]), [0, 5]);
    assert.deepEqual(geometry.fitRange([-9, 7]), [-9, 7]);
    assert.deepEqual(geometry.ticks([-1.1, 2.8], 4).values, [-1, 0, 1, 2]);
    assert.equal(geometry.label(59123.000001, 0.000001, 4), "59123.0000010");
});

test("calendar ticks are UTC January 1 boundaries and thin by whole years", () => {
    assert.deepEqual(geometry.yearTicks([58848.8, 59580], 10), [
        {label: "2020", value: 58849},
        {label: "2021", value: 59215},
        {label: "2022", value: 59580},
    ]);
    assert.deepEqual(geometry.yearTicks([58849.000001, 59214.999999], 10), []);
    assert.deepEqual(geometry.yearTicks([51544, 58849], 2), [
        {label: "2000", value: 51544},
        {label: "2010", value: 55197},
        {label: "2020", value: 58849},
    ]);
    const ancient = Date.parse("0050-01-01T00:00:00Z") / 86400000 + 40587;
    assert.deepEqual(geometry.yearTicks([ancient, ancient + 1], 10), [{label: "50", value: ancient}]);
});

test("UTC ticks and sample hit testing span both Unix limits", () => {
    for (const year of [1901, 1969, 1970, 2000, 2038, 2040, 2050, 2100, 2106]) {
        const value = 40587 + Date.UTC(year, 0, 1) / 86400000;
        assert.deepEqual(geometry.yearTicks([value - 1, value + 1], 5), [{label: String(year), value}]);
    }
    const times = Float64Array.from([2147483646, 2147483647, 2147483648, 2147483649, 2147483650],
                                    seconds => 40587 + seconds / 86400);
    const edges = geometry.edges(times);
    const axis = geometry.axis([edges[0], edges.at(-1)], 38, 804);
    times.forEach((time, index) => {
        assert.equal(geometry.bin(edges, axis.fromPixel(axis.toPixel(time))), index);
    });
});

test("native comparison uses closed outer edges and breaks midpoint ties toward higher velocity", () => {
    for (const axis of [[-6, -4, 0], [0, -4, -6]]) {
        for (const [requested, actual] of [[-7, -6], [-6, -6], [-5.01, -6], [-5, -4], [-2, 0], [2, 0]]) {
            assert.equal(geometry.nativeChannel(axis, requested), axis.indexOf(actual));
        }
        for (const v of [-7.000001, 2.000001, NaN]) assert.equal(geometry.nativeChannel(axis, v), -1);
    }
    assert.equal(geometry.nativeChannel([3], 3.5), 0);
    assert.equal(geometry.nativeChannel([3], 2.49), -1);
    assert.equal(geometry.nativeChannel([], 0), -1);
    for (const offset of [0, 0.06, -0.07]) {
        const axis = Float64Array.from({length: 801}, (_, i) => -20 + i * 0.13 + offset);
        const edges = geometry.edges(axis);
        const reversed = axis.slice().reverse();
        for (const v of [...axis, ...edges]) {
            assert.equal(geometry.nativeChannel(axis, v), geometry.bin(edges, v));
            assert.equal(geometry.nativeChannel(reversed, v), axis.length - 1 - geometry.bin(edges, v));
        }
    }
});
