"use strict";

const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {resolve} = require("node:path");
const {test} = require("node:test");
const {runInThisContext} = require("node:vm");
const scripts = ["plot_geometry", "light_panels", "light_figure"].map(file =>
    readFileSync(resolve(__dirname, "../src/rt4_online/static/scripts", file + ".js"), "utf8"));
const {LightPanelModel, lightExtents, lightNearest, lightPanelGroup, lightCaption, lightRows} = runInThisContext(
    scripts.join("\n") + "\n({LightPanelModel, lightExtents, lightNearest, lightPanelGroup, lightCaption, lightRows})");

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

test("figure keys wrap visible series, retain custom titles and share space only within a row", () => {
    const ink = {measureText: text => ({width: text.length * 8})};
    const traces = Array.from({length: 15}, (_, id) => ({id, name: "Integral · I · [" + id + ", 20] km/s"}));
    const chart = {traces, hidden: new Set(), showLegend: true, panelTitle: "Second window",
        frame: {labels: {y: {title: "Integrated flux (Jy km/s)"}}}};
    const dense = lightCaption(ink, chart, 800);
    assert.equal(dense.legend.length, 15);
    assert.ok(!dense.overflow);
    chart.hidden = new Set(traces.slice(1).map(t => t.id));
    const one = lightCaption(ink, chart, 800);
    assert.equal(one.legend.length, 1);
    assert.ok(one.height < dense.height);
    assert.equal(one.legend[0].trace, traces[0]);
    const baseline = lightRows([one, one, one, one], 2);
    const grid = lightRows([dense, one, one, one], 2);
    assert.equal(grid.height - baseline.height, dense.height - one.height);
    assert.equal(grid.rows[1].size, baseline.rows[1].size);
    assert.equal(grid.rows[1].offset, grid.rows[0].size);
    assert.equal(lightRows([dense, one], 1).rows[1].key, one.height);
    assert.equal(lightRows([one, dense], 2).rows[0].key, dense.height);
    chart.showLegend = false;
    assert.equal(lightCaption(ink, chart, 800, 280).legend.length, 0);
    assert.equal(lightCaption(ink, chart, 800).legend.length, 1);
    chart.showLegend = true;
    chart.hidden.clear();
    assert.ok(lightCaption(ink, chart, 400, 280, 3).overflow);
});
