const assert = require("node:assert/strict");
const test = require("node:test");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");

const {curveDates, curveSpan, plotGeometry} = vm.runInNewContext(
    ["plot_geometry", "curve_time"].map(name =>
        fs.readFileSync(path.join(__dirname, "../src/rt4_online/static/scripts", name + ".js"), "utf8")
    ).join("\n") + "\n({curveDates, curveSpan, plotGeometry})"
);

test("compact UTC MJD labels retain distinct endpoints and exact details", () => {
    assert.equal(curveDates(58739.55372685185, 59341.88960648148), "MJD 58739.55373–59341.88961");
    assert.equal(curveDates(59999.999999, 60001), "MJD 60000.00000–60001.00000");
    assert.equal(curveDates(60000, 60000), "MJD 60000.00000–60000.00000");
    assert.equal(curveDates(60000, 60000.000001), "MJD 60000.000000–60000.000001");
    const near = 60000.00000000001;
    assert.equal(curveDates(60000, near, true), "MJD 60000–" + near);
    assert.equal(curveDates(60000, near), "MJD 60000.00000000000–" + near);
    assert.deepEqual([...curveSpan([60000, near], "custom", near, near)], [1, 1]);
});

test("positive cell overlap respects masked gaps and includes all duplicate rows", () => {
    const times = [1, 2, 2, 6, 40, 40, 42];
    const visible = (x, gap = 30) => [...curveSpan(times, "viewport", null, null,
        {time: plotGeometry.temporalCoverage(times, gap), frame: {range: {x}}})];
    assert.deepEqual(visible([1.5, 4]), [1, 2]);
    assert.deepEqual(visible([3, 25.1]), [1, 5]);
    assert.throws(() => visible([21, 25]), /No observations/);
    assert.deepEqual(visible([21, 25], Infinity), [3, 5]);
    assert.deepEqual([...curveSpan(times, "custom", 2, 40)], [1, 5]);
    assert.deepEqual([...curveSpan(times, "full")], [0, 6]);
    for (const [a, b] of [[NaN, 2], [1, Infinity], [6, 4], [7, 9]]) {
        assert.throws(() => curveSpan(times, "custom", a, b));
    }
});
