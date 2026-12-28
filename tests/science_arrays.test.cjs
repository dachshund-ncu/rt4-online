"use strict";

const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {resolve} = require("node:path");
const {test} = require("node:test");
const {runInThisContext} = require("node:vm");

const source = resolve(__dirname, "../src/rt4_online/static/scripts/science_arrays.js");
const {decode} = runInThisContext(readFileSync(source, "utf8") + "\nscienceArrays");
const expected = {kind: "dynamic", datasetId: "dataset", revision: "revision", polarization: "V",
    observationIds: ["a", "b"]};

function packet(change = () => {}) {
    const header = {
        version: 1, kind: "dynamic", dataset_id: "dataset", revision: "revision",
        byte_order: "little", layout: "C", missing: "nonfinite",
        arrays: [
            {name: "velocity", dtype: "<f8", shape: [3], offset: 0},
            {name: "mjd", dtype: "<f8", shape: [2], offset: 24},
            {name: "amplitude", dtype: "<f4", shape: [3, 2], offset: 40},
            {name: "color_rms", dtype: "<f8", shape: [2], offset: 64},
        ],
        data: {dimensions: ["velocity", "observation"], observation_ids: ["a", "b"], polarization: "V"},
    };
    change(header);
    const json = new TextEncoder().encode(JSON.stringify(header));
    const first = Math.ceil((8 + json.length) / 8) * 8;
    const buffer = new ArrayBuffer(first + 80);
    const bytes = new Uint8Array(buffer);
    bytes.set([82, 84, 52, 66]);
    bytes.set(json, 8);
    const view = new DataView(buffer);
    view.setUint32(4, json.length, true);
    [-1, 0, 1, 59701.123456789, 59701.123457789].forEach((value, i) => view.setFloat64(first + i * 8, value, true));
    [1, 2, NaN, 4, -5, 6].forEach((value, i) => view.setFloat32(first + 40 + i * 4, value, true));
    [0.125, 0.375].forEach((value, i) => view.setFloat64(first + 64 + i * 8, value, true));
    return buffer;
}

test("decodes aligned numerical views with the scientific matrix orientation", () => {
    const buffer = packet();
    const decoded = decode(buffer, expected);
    assert.ok(decoded.amplitude instanceof Float32Array);
    assert.ok(decoded.velocity instanceof Float64Array);
    assert.deepEqual([...decoded.velocity], [-1, 0, 1]);
    assert.deepEqual([...decoded.amplitude], [1, 2, NaN, 4, -5, 6]);
    assert.deepEqual([...decoded.mjd], [59701.123456789, 59701.123457789]);
    assert.deepEqual([...decoded.color_rms], [0.125, 0.375]);
    if (new Uint8Array(new Uint16Array([1]).buffer)[0] === 1) assert.equal(decoded.amplitude.buffer, buffer);
});

test("rejects malformed, truncated and inconsistent packets", () => {
    const base = packet();
    const corruptions = [
        base.slice(0, -1), base.slice(0, 7),
        packet(header => { header.arrays[2].shape = [2, 3]; }),
        packet(header => { header.arrays[2].shape = [3, Number.MAX_SAFE_INTEGER]; }),
        packet(header => { header.arrays[2].dtype = "<i4"; }),
        packet(header => { header.arrays[3].offset = 62; }),
        packet(header => { header.version = 2; }),
        packet(header => { header.byte_order = "big"; }),
        packet(header => { header.data.observation_ids.reverse(); }),
        packet(header => { header.data.polarization = "I"; }),
        packet(header => { header.data.mjd = []; }),
    ];
    for (const payload of corruptions) assert.throws(() => decode(payload, expected), /invalid/);
    assert.throws(() => decode(base, {...expected, revision: "old"}), /dataset changed/);
});

function analysisPacket(kind, fields, change = () => {}, values = {}) {
    let size = 0;
    const arrays = fields.map(([name, count]) => {
        const entry = {name, dtype: "<f8", shape: [count], offset: size};
        size += count * 8;
        return entry;
    });
    const data = {
        observation_ids: ["a", "b"],
        epoch_range: {first: {id: "a"}, last: {id: "b"}, first_epoch: 2, last_epoch: 3},
    };
    if (kind === "integrated") {
        data.channel_bounds = [40, 45];
        data.sampled_channels = [40, 45];
    }
    const header = {kind, version: 1, dataset_id: "dataset", revision: "revision",
        byte_order: "little", layout: "C", missing: "nonfinite", arrays, data};
    change(header);
    const json = new TextEncoder().encode(JSON.stringify(header));
    const start = Math.ceil((8 + json.length) / 8) * 8;
    const buffer = new ArrayBuffer(start + size);
    new Uint8Array(buffer).set([82, 84, 52, 66]);
    new Uint8Array(buffer).set(json, 8);
    const view = new DataView(buffer);
    view.setUint32(4, json.length, true);
    let index = 0;
    for (const [name, count] of fields) {
        for (let i = 0; i < count; i++, index++) view.setFloat64(start + index * 8, values[name]?.[i] ?? index + 0.125, true);
    }
    return buffer;
}

for (const kind of ["average", "diagnostics", "integrated"]) {
    test(`validates ${kind} dimensions, revision and explicit scientific range`, () => {
        const polarizations = ["I", "V", "LHC", "RHC"];
        const fields = kind === "average" ? [["velocity", 3]] : [["mjd", 2]];
        if (kind !== "diagnostics") fields.push(...polarizations.map(pol => [`amplitude.${pol}`, kind === "average" ? 3 : 2]));
        fields.push(...polarizations.map(pol => [`rms.${pol}`, kind === "average" ? 1 : 2]));
        if (kind === "diagnostics") fields.push(["tsys", 2]);
        if (kind === "integrated") fields.push(["velocity_start", 2], ["velocity_end", 2]);
        const range = {...expected, kind, firstEpoch: 2, lastEpoch: 3, lower: 40, upper: 45};
        const packet = analysisPacket(kind, fields);
        const data = decode(packet, range);
        assert.deepEqual(data.observation_ids, ["a", "b"]);
        assert.equal(data.rms.I.length, kind === "average" ? 1 : 2);
        assert.equal((data.velocity ?? data.mjd)[0], 0.125);
        assert.throws(() => decode(packet.slice(0, -1), range), /invalid/);
        assert.throws(() => decode(packet, {...range, revision: "expired"}), /dataset changed/);
        assert.throws(() => decode(packet, {...range, firstEpoch: 1}), /invalid/);
        assert.throws(() => decode(analysisPacket(kind, fields, header => {
            header.arrays.at(-1).shape = [fields.at(-1)[1] + 1];
        }), range), /invalid/);
        if (kind === "integrated") assert.throws(() => decode(packet, {...range, upper: 46}), /invalid/);
    });
}

test("physical integrals require the selected epochs, velocity bounds, operation and product unit", () => {
    const kind = "physical-integrated";
    const fields = ["mjd", ...["amplitude", "rms"].flatMap(key => ["I", "V", "LHC", "RHC"].map(pol => key + "." + pol)),
        "velocity_start", "velocity_end", "channel_count"].map(key => [key, 2]);
    const range = {...expected, kind, firstEpoch: 2, lastEpoch: 3, velocityMin: -8, velocityMax: 3};
    const payload = (changes, values) => analysisPacket(kind, fields, ({data}) => Object.assign(data, {
        velocity_bounds: [-8, 3], amplitude_unit: {unit: "Jy"}, integrated_unit: "Jy km/s",
        integration_method: "native trapezoids",
        operation: "physical velocity integration", velocity_bounds_convention: "inclusive native channel centers",
        ...changes,
    }), {velocity_start: [-8, -7], velocity_end: [3, 2], channel_count: [12, 10], ...values});
    assert.equal(decode(payload(), range).integrated_unit, "Jy km/s");
    assert.equal(decode(payload({amplitude_unit: {unit: null}, integrated_unit: null}), range).integrated_unit, null);
    for (const change of [{velocity_bounds: [-7, 3]}, {operation: "average over velocity"}, {integrated_unit: "Jy"},
        {observation_ids: ["b", "a"]}, {velocity_bounds_convention: "exclusive"}]) {
        assert.throws(() => decode(payload(change), range), /invalid/);
    }
    for (const values of [{velocity_start: [-9]}, {velocity_end: [4]}, {channel_count: [1.5]},
        {channel_count: [1], velocity_end: [-8]}, {channel_count: [0], velocity_start: [NaN], velocity_end: [NaN]}]) {
        assert.throws(() => decode(payload({}, values), range), /invalid/);
    }
    const missing = Object.fromEntries(fields.slice(1, 9).map(([field]) => [field, [NaN, NaN]]));
    const data = decode(payload({}, {...missing, channel_count: [0, 1], velocity_start: [NaN, 1], velocity_end: [NaN, 1]}), range);
    assert.deepEqual([...data.channel_count], [0, 1]);
});

test("period searches must match the collected observable and partition its observation slice", () => {
    const kind = "periodicity-search", observationIds = ["a", "b", "c", "d", "e"];
    const source = {source_type: "velocity_integral", polarization: "V", unit: null,
        velocity_selection: {velocity_min: -8, velocity_max: 3}, observation_range: {first: "a", last: "e"}};
    const request = {...expected, kind, observationIds, source, integrationMethod: "native trapezoids"};
    const fields = ["frequency", "period", "power", "fap", "ordinary_window", "weighted_window",
        "used_index", "effective_uncertainty", "weight"].map(name => [name, 4]);
    const packet = (changes, indices = [0, 1, 3, 4]) => analysisPacket(kind, fields, ({data}) => Object.assign(data, {
        search_id: "search", grid: {frequency_count: 4}, rejected: [{source_index: 2}], observation_ids: observationIds,
        provenance: {...source, amplitude_unit: null, integrated_unit: null, integration_method: "native trapezoids", ...changes},
    }), {used_index: indices});
    assert.deepEqual([...decode(packet(), request).used_index], [0, 1, 3, 4]);
    for (const change of [{source_type: "velocity_average"}, {polarization: "I"}, {amplitude_unit: "Jy"},
        {integrated_unit: "Jy km/s"}, {velocity_selection: {velocity_min: -8, velocity_max: 4}},
        {observation_range: {first: "b", last: "e"}}, {integration_method: "mean"}]) {
        assert.throws(() => decode(packet(change), request), /invalid/);
    }
    for (const indices of [[0, 1, 2, 4], [0, 1, 3, 3], [0, 1, 3, 5], [0, 1.1, 3, 4]]) {
        assert.throws(() => decode(packet({}, indices), request), /invalid/);
    }
});

test("normalized folds require aligned and internally consistent Float64 cycle rows", () => {
    const kind = "periodicity-fold";
    const request = {...expected, kind, searchId: "s", usedCount: 2, normalize: true};
    const arrays = {phase: [.1, .2], cycle_index: [-5, -5], cycle_min: [-1, -1], cycle_max: [2, 2],
        cycle_range: [3, 3], cycle_count: [2, 2], normalized_value: [0, 1],
        normalized_stored_uncertainty: [.1, .3], normalized_effective_uncertainty: [.2, .4]};
    const fields = Object.keys(arrays).map(key => [key, 2]);
    const payload = (changes = {}) => analysisPacket(kind, fields, ({data}) => Object.assign(data, {
        search_id: "s", cycle_summary: {represented: 1, normalized: 1, singleton: 0, constant: 0, observations: 2},
    }), {...arrays, ...changes});
    assert.deepEqual([...decode(payload(), request).normalized_value], [0, 1]);
    for (const change of [{cycle_index: [-5, -2]}, {cycle_count: [1, 2]}, {phase: [0, 1]},
        {cycle_min: [0, -1]}, {cycle_range: [1, 3]}, {normalized_value: [NaN, 1]},
        {normalized_effective_uncertainty: [-1, 0]}]) assert.throws(() => decode(payload(change), request));
    assert.throws(() => decode(payload(), {...request, normalize: false}));
    assert.throws(() => decode(payload(), {...request, searchId: "stale"}));
});

test("mixed precision circular rows are borrowed and Stokes scratch is lazy and bounded", () => {
    const LHC = Float64Array.of(6, 10, 0, -4, NaN, 1, 1, 1, 3.4028234663852886e38);
    const RHC = Float64Array.of(10, 6, 0, -2, 7, NaN, 1 + 2 ** -52, 1 + 2 ** -23, 3.4028234663852886e38);
    const a = scienceArrays.circularSamples({LHC, RHC}, [8, 4], [7, 2]);
    assert.equal(a.values("LHC"), LHC);
    assert.equal(a.values("RHC"), RHC);
    assert.equal(a.row("LHC", 1).buffer, LHC.buffer);
    assert.deepEqual([...a.row("V", 0, 0, 4)], [2, -2, 0, 1]);
    assert.equal(a.at("V", 0, 6), 2 ** -53);
    assert.equal(a.at("V", 1), 2 ** -24);
    assert.equal(a.derivedBytes, 0);
    const i = a.values("I");
    assert.deepEqual([...i], [8, 8, 0, -3, NaN, NaN, 1, 1, Infinity]);
    const v = a.values("V");
    assert.equal(v, i);
    assert.deepEqual([...v], [2, -2, 0, 1, NaN, NaN, 2 ** -53, 2 ** -24, 0]);
    assert.equal(a.derivedBytes, LHC.byteLength);
    const profile = scienceArrays.circularSamples({LHC: Float32Array.of(0,20,2,0,0),
        RHC: Float32Array.of(0,18,10,0,0)}, [4], [5]);
    assert.deepEqual([...profile.values("V")], [0,-1,4,0,0]);
});

test("circular map validates per-row precision, noise, counts and ownership", () => {
    const directory = [["velocity", 5], ["mjd", 2], ["amplitude.LHC", 5], ["amplitude.RHC", 5],
        ...["color_rms", "rms"].flatMap(key => ["I", "V", "LHC", "RHC"].map(pol => [key + "." + pol, 2]))];
    const make = (change = () => {}) => analysisPacket("native-map", directory, p => {
        Object.assign(p.data, {channel_counts:[2,3], transport:"circular", stokes_bytes:[4,8]});
        change(p);
    });
    const check = {...expected, kind:"native-map", circular:true, polarization:undefined};
    const result = decode(make(), check);
    assert.deepEqual([...result.samples.offsets], [0,2,5]);
    assert.equal(result.samples.derivedBytes, 0);
    for (const change of [h=>h.data.stokes_bytes.pop(), h=>h.data.stokes_bytes[0]=2,
        h=>h.data.channel_counts.pop(), h=>h.data.observation_ids.reverse(),
        h=>h.arrays[3].name="amplitude.V", h=>h.arrays.pop(), h=>h.revision="bad"]) {
        assert.throws(()=>decode(make(change),check));
    }
});

test("comparison preserves physical coordinates, missing samples, edges, units and signed amplitudes", () => {
    const geometry = readFileSync(resolve(__dirname, "../src/rt4_online/static/scripts/plot_geometry.js"), "utf8");
    const lookup = runInThisContext(`(() => { ${geometry}\n${readFileSync(source, "utf8")}\nreturn scienceArrays.compareNative; })()`);
    const spectrum = (velocity, unit) => ({
        velocity, amplitude_unit: {unit, declared: unit ? [unit] : []},
        amplitude: {V: [0, -0.000001, NaN, 0, 0], I: [0, 0, 3, 5, 0]},
    });
    const first = spectrum([-6, -5.012, -4, -3, -2], "K");
    const second = spectrum([-2, -3, -4, -4.987, -6], "Jy");
    const third = spectrum([2, 3, 4, 5, 6], null);
    const requested = -5;
    assert.deepEqual(lookup(first, "V", requested, 1),
        {channel: 2, actual: -5.012, delta: -5.012 - requested, amplitude: -0.000001, unit: "K"});
    assert.deepEqual(lookup(second, "I", requested, 1),
        {channel: 4, actual: -4.987, delta: -4.987 - requested, amplitude: 5, unit: "Jy"});
    assert.deepEqual(lookup(third, "I", requested, 1), {reason: "Outside coverage", unit: "Unknown"});
    assert.equal(lookup(first, "V", -3, 1).amplitude, 0);
    assert.deepEqual(lookup(first, "V", -4, 1),
        {channel: 3, actual: -4, delta: 0, reason: "Non-finite sample", unit: "K"});
    for (const v of [-6, -2]) assert.equal(lookup(first, "I", v, 1).reason, "Edge zeroed");
});
