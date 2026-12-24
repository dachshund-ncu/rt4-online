"use strict";

const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {resolve} = require("node:path");
const {test} = require("node:test");
const {runInThisContext} = require("node:vm");
const scripts = ["plot_geometry", "light_panels"].map(file =>
    readFileSync(resolve(__dirname, "../src/rt4_online/static/scripts", file + ".js"), "utf8"));
const {LightPanelModel, lightExtents, lightNearest, lightPanelGroup} = runInThisContext(
    scripts.join("\n") + "\n({LightPanelModel, lightExtents, lightNearest, lightPanelGroup})");

function trace(id, operation, x, y, error, unit = "Jy", status) {
    return {id, x, y, error, bounds: lightExtents({x, y, error}),
        group: lightPanelGroup({operation, uid: id, data: {amplitude_unit: {unit, status},
            integrated_unit: unit && unit + " km/s"}})};
}

const single = trace("a", "single_velocity", [59000, 59002, 59012], [-2, NaN, 4], [1, 200, .5]);
const mean = trace("b", "velocity_average", [59004], [3], [NaN]);
const integral = trace("c", "velocity_integral", [58996, 59002, 59016], [6, 6, 6]);
const reference = new Map([single, mean, integral].map(t => [t.id, t]));

test("physical identity, conservative units and separate position and linewidth", () => {
    const model = new LightPanelModel();
    const rows = [...reference.values(),
        trace("d", "velocity_average", [], [], [], "K"),
        trace("e", "single_velocity", [], [], [], null),
        trace("f", "velocity_average", [], [], [], null, "incomplete"),
        trace("g", "velocity_average", [], [], [], null, "incomplete"),
        ...["peak_velocity", "velocity_centroid", "fwhm"].map(k => trace(k, k, [], []))];
    model.sync(new Map(rows.map(t => [t.id, t])));
    assert.deepEqual(model.panels.map(p => p.ids), [["a", "b"], ["d"], ["e"], ["f"], ["g"],
        ["c"], ["peak_velocity", "velocity_centroid"], ["fwhm"]]);
    assert.equal(model.move("a", model.panels[5]), false);
    const custom = model.create("Separate");
    assert.ok(model.move("b", custom));
    assert.equal(model.move("d", custom), false);
    model.remove(model.panels.indexOf(custom));
    assert.deepEqual(model.panels[0].ids, ["a", "b"]);
    assert.equal(model.traces.get("b").y, mean.y);
    model.sync(new Map());
    assert.equal(model.panels.length, 0);
});

test("shared MJD, independent Y and nearest actual timestamp across gaps", () => {
    const model = new LightPanelModel();
    model.sync(reference);
    const [a, b] = model.panels;
    const hidden = new Set();
    assert.deepEqual(model.fit(model.panels, "x", hidden), [58995, 59017]);
    assert.deepEqual(model.fit([a], "y", hidden), [-3.375, 4.875]);
    assert.deepEqual(model.fit([b], "y", hidden), [5.7, 6.3]);
    b.enabled = false;
    assert.deepEqual(model.fit(model.panels, "x", hidden), [58999.4, 59012.6]);
    hidden.add("a");
    assert.deepEqual(model.fit(model.panels, "x", hidden), [59003.5, 59004.5]);
    hidden.add("b");
    assert.equal(model.fit(model.panels, "x", hidden), null);
    assert.equal(lightNearest(single, 59002, .2), -1);
    assert.equal(lightNearest(integral, 59002, .2), 1);
    assert.equal(lightNearest(single, 59010, .2), -1);
    assert.equal(lightNearest(single, 59011.95, .2), 2);
    assert.equal(lightNearest(mean, 59012, .2), -1);
});

test("65000 samples remain borrowed through grouping, split and restore", () => {
    const data = Float64Array.from({length: 65000}, (_, i) => 50000 + i * .013);
    const t = trace("d", "velocity_integral", data, data);
    const model = new LightPanelModel();
    const entries = new Map([...reference, [t.id, t]]);
    for (let n = 0; n < 100; ++n) {
        model.sync(entries);
        model.move(t.id, model.create());
        model.automatic();
        assert.equal(model.traces.get(t.id).y, data);
    }
    assert.equal(lightNearest(t, data[64000], 1e-4), 64000);
});
