"use strict";

const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {resolve} = require("node:path");
const {test} = require("node:test");
const {runInThisContext} = require("node:vm");
const scripts = ["science_arrays", "plot_geometry", "line_plot", "light_panels", "profile_intervals"]
    .map(name => readFileSync(resolve(__dirname, "../src/rt4_online/static/scripts", name + ".js"), "utf8"));
const {prepareProfileInterval, profileIntervalCsv, lightExtents, LinePlot, scienceArrays} =
    runInThisContext(scripts.join("\n") +
        "\n({prepareProfileInterval, profileIntervalCsv, lightExtents, LinePlot, scienceArrays})");

function bind(rows, operation = "fwhm") {
    const x = rows.map(r => r[0]), y = rows.map(r => r[1]);
    const data = {mjd: x, profile: {[operation]: y}, velocity_bounds: [-8, 3],
        profile_status: rows.map(() => "detected"), observation_ids: rows.map((r,i) => r[5] ?? "obs-" + (3*i+1))};
    const interval = {draws: 1000, seed: 69, level: .6827};
    for (const k of [...scienceArrays.intervalFields, ...scienceArrays.intervalMeta]) interval[k] = rows.map(() => NaN);
    Object.assign(interval, {mjd: x.slice(), value: y.slice(), lower: rows.map(r => r[2]),
        upper: rows.map(r => r[3]), status: rows.map(r => r[4] ?? "truncated")});
    prepareProfileInterval(interval, data, operation);
    return {x, y, operation, data, interval, polarization: "I", points: true};
}

function paint(trace, range, connected = false) {
    const path = [], points = [];
    const ink = {save() {}, restore() {}, stroke() {}, fill() {}, beginPath() {},
        moveTo(x,y) { path.push([x,y]); }, lineTo(x,y) { path.push([x,y]); },
        arc(x,y) { points.push([x,y]); }};
    const frame = {ink, range: {x: range}, x: {toPixel: x => 2*x-15}, y: {toPixel: y => 80-3*y}};
    LinePlot.prototype.drawTrace(frame, {...trace, connected});
    return {path, points};
}

test("FWHM flags, duplicate times, bounds, hover and asymmetric endpoints use the same observation", () => {
    const rows = [[11,4,1,6], [11,7,105,107], [12,9,.2,.3], [13,10,9,17], [14,NaN,0,40],
        [15,8,9,7], [16,6,6+1e-15,9], [17,8,0,NaN], [18,8,0,28,"insufficient"]];
    const t = bind(rows), a = t.interval;
    assert.deepEqual(rows.map((_,i) => a.visible(i)), [true,false,false,true,false,false,true,false,false]);
    assert.deepEqual(lightExtents(t).y, [1,17]);
    assert.equal(bind([[NaN,3,1,5]]).interval.visible(0), false);
    assert.deepEqual(paint(t,[11,13]), {
        points: [[7,68],[7,59],[9,53],[11,50]],
        path: [[4,62],[10,62],[7,62],[7,77],[4,77],[10,77],
            [8,29],[14,29],[11,29],[11,53],[8,53],[14,53],
            [11,68],[11,59],[13,53],[15,50]]});
    assert.deepEqual(paint(t,[12,12]).path, [[13,53]]);
    assert.ok(paint(t,[11,13],true).path.every(([,y]) => y >= 29 && y <= 77));
    const [header,...csv] = profileIntervalCsv(t).split("\n").map(row => row.slice(1,-1).split('","'));
    for (const [i,row] of csv.entries()) {
        const get = k => row[header.indexOf(k)];
        assert.equal(get("observation_id"), t.data.observation_ids[i]);
        assert.equal(get("value"), String(rows[i][1]));
        assert.equal(get("mjd"), String(rows[i][0]));
        assert.equal(get("lower"), String(rows[i][2]));
        assert.equal(get("upper"), String(rows[i][3]));
        assert.equal(get("measurement_outside_interval"), String(i === 1 || i === 2));
        assert.equal(get("status"), a.status[i]);
        assert.ok(a.tip(i).includes(get("observation_id")));
        assert.equal(a.tip(i).includes("Bar hidden"), i === 1 || i === 2);
    }
    assert.match(a.tip(1), /truncated.*105\.000.*107\.000.*outside/);
    assert.equal(bind(rows,"peak_velocity").interval.visible(1), true);
    for (const field of ["mjd","value"]) {
        const stale = {...a, [field]: a[field].slice().reverse()};
        assert.throws(() => prepareProfileInterval(stale,t.data,t.operation), /does not match/);
    }
});

if (process.env.RT4069_PRIVATE) {
    for (const mass of ["68","95"]) test("private native FWHM replay " + mass, () => {
        const path = resolve(process.env.RT4069_PRIVATE, "online" + mass + ".tsv");
        const records = readFileSync(path, "utf8").trim().split("\n").map(line => line.split("\t"));
        const sorted = records.sort((a,b) => +a[2] - +b[2]);
        const t = bind(sorted.map(([id,pol,x,y,l,u,status]) => [+x,+y,+l,+u,status,id + "/" + pol]));
        const {interval: a} = t;
        a.level = mass === "68" ? .6827 : .9545;
        const legacy = paint({...t, interval: {...a, visible: () => true}}, [t.x[0],t.x.at(-1)]);
        const [header,...csv] = profileIntervalCsv(t).split("\n").map(row => row.slice(1,-1).split('","'));
        const {path: commands, points} = paint(t,[t.x[0],t.x.at(-1)]);
        assert.equal(points.length, records.length);
        let cursor = 0;
        for (const [i,record] of sorted.entries()) {
            const outside = record[7] === "True";
            const column = key => csv[i][header.indexOf(key)];
            assert.equal(column("observation_id"), t.data.observation_ids[i]);
            assert.equal(column("measurement_outside_interval"), String(outside));
            assert.equal(+column("lower"), a.lower[i]);
            assert.equal(+column("upper"), a.upper[i]);
            assert.deepEqual(legacy.path[i*6+2], [2*t.x[i]-15,80-3*a.upper[i]]);
            assert.deepEqual(legacy.path[i*6+3], [2*t.x[i]-15,80-3*a.lower[i]]);
            assert.equal(a.visible(i), !outside);
            assert.equal(a.tip(i).includes("Bar hidden"), outside);
            assert.ok(a.tip(i).includes(t.data.observation_ids[i]));
            if (outside) continue;
            const x = 2*t.x[i]-15;
            assert.deepEqual(commands[cursor+2],[x,80-3*a.upper[i]]);
            assert.deepEqual(commands[cursor+3],[x,80-3*a.lower[i]]);
            cursor += 6;
        }
        assert.equal(commands.length-cursor,points.length);
    });
}
