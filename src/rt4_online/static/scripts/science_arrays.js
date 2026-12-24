"use strict";

const scienceArrays = (() => {
    const mediaType = "application/vnd.rt4.arrays";
    const polarizations = ["I", "V", "LHC", "RHC"];
    const amplitudes = polarizations.map(pol => `amplitude.${pol}`);
    const errors = polarizations.map(pol => `rms.${pol}`);
    const cycleFields = ["cycle_index", "cycle_min", "cycle_max", "cycle_range", "cycle_count",
        "normalized_value", "normalized_stored_uncertainty", "normalized_effective_uncertainty"];
    const fields = {
        dynamic: ["velocity", "mjd", "amplitude", "color_rms"],
        "native-map": ["velocity", "mjd", "amplitude", "color_rms"],
        spectrum: ["velocity", ...amplitudes],
        light: ["mjd", ...amplitudes, ...errors],
        "physical-light": ["mjd", ...amplitudes, ...errors, "native_channel", "native_velocity"],
        "velocity-average": ["mjd", ...amplitudes, ...errors, "velocity_start", "velocity_end", "channel_count"],
        average: ["velocity", ...amplitudes, ...errors],
        diagnostics: ["mjd", ...errors, "tsys"],
        integrated: ["mjd", ...amplitudes, ...errors, "velocity_start", "velocity_end"],
        "physical-integrated": ["mjd", ...amplitudes, ...errors, "velocity_start", "velocity_end", "channel_count"],
        "periodicity-search": ["frequency", "period", "power", "fap", "ordinary_window", "weighted_window",
            "used_index", "effective_uncertainty", "weight"],
        "periodicity-fold": ["phase"],
    };
    const littleEndian = new Uint8Array(new Uint16Array([1]).buffer)[0] === 1;
    const align = (offset, bytes) => Math.ceil(offset / bytes) * bytes;
    const object = value => Boolean(value && typeof value === "object" && !Array.isArray(value));
    const invalid = () => new Error("The scientific array response is invalid. Reload the workspace to retry.");

    function checkIntegralSamples(data) {
        const [lower, upper] = data.velocity_bounds;
        for (let i = 0; i < data.mjd.length; i++) {
            const count = data.channel_count[i], start = data.velocity_start[i], end = data.velocity_end[i];
            if (!Number.isSafeInteger(count) || count < 0) throw invalid();
            if (count === 0) {
                if (Number.isFinite(start) || Number.isFinite(end)) throw invalid();
            } else if (!(lower <= start && end <= upper && (count === 1 ? start === end : start < end))) {
                throw invalid();
            }
            if (count < 2 && polarizations.some(pol =>
                Number.isFinite(data.amplitude[pol][i]) || Number.isFinite(data.rms[pol][i]))) throw invalid();
        }
    }

    function checkSearch(data, {source, integrationMethod}) {
        // A mean and an integral can have identical epochs, velocity bounds and undeclared units.
        const p = data.provenance;
        if (!source || p?.source_type !== source.source_type || p.polarization !== source.polarization ||
            p.amplitude_unit !== source.unit || !object(p.velocity_selection) ||
            Object.keys(p.velocity_selection).length !== Object.keys(source.velocity_selection).length ||
            Object.entries(source.velocity_selection).some(([key, value]) => p.velocity_selection[key] !== value)) throw invalid();
        if (source.source_type === "velocity_integral" &&
            (p.integrated_unit !== source.unit || p.integration_method !== integrationMethod ||
             p.observation_range?.first !== source.observation_range.first ||
             p.observation_range?.last !== source.observation_range.last)) throw invalid();

        // Folded samples and exclusions both index the collected slice, including its missing rows.
        const seen = new Uint8Array(data.observation_ids.length);
        function claim(index) {
            if (!Number.isSafeInteger(index) || index < 0 || index >= seen.length || seen[index]) throw invalid();
            seen[index] = 1;
        }
        data.used_index.forEach(claim);
        for (const row of data.rejected) claim(row?.source_index);
    }

    function checkFold(data, expected) {
        if (data.phase.some(x => !(x >= 0 && x < 1))) throw invalid();
        const summary = data.cycle_summary;
        if (!expected.normalize) {
            if (summary !== undefined) throw invalid();
            return;
        }
        if (!object(summary)) throw invalid();
        const cycles = new Map();
        let observations = 0, normalized = 0, singleton = 0, constant = 0;
        for (let i = 0; i < data.phase.length; i++) {
            const k = data.cycle_index[i], count = data.cycle_count[i];
            const low = data.cycle_min[i], high = data.cycle_max[i], y = data.normalized_value[i];
            if (!Number.isSafeInteger(k) || !Number.isSafeInteger(count) || count < 1 ||
                !Number.isFinite(low) || !Number.isFinite(high) || low > high ||
                high - low !== data.cycle_range[i] || (count === 1 && high !== low)) throw invalid();
            if (!cycles.has(k)) {
                cycles.set(k, {low, high, count, seen: 0});
                if (count === 1) singleton++;
                else if (high === low) constant++;
                else normalized++;
            }
            const c = cycles.get(k);
            if (low !== c.low || high !== c.high || count !== c.count) throw invalid();
            c.seen++;
            if (high > low) {
                if (!(y >= 0 && y <= 1)) throw invalid();
                observations++;
            } else if (!Number.isNaN(y)) throw invalid();
            for (const e of [data.normalized_stored_uncertainty[i], data.normalized_effective_uncertainty[i]]) {
                if (!Number.isNaN(e) && (high === low || !Number.isFinite(e) || e < 0)) throw invalid();
            }
        }
        for (const c of cycles.values()) if (c.seen !== c.count) throw invalid();
        if (summary.represented !== cycles.size || summary.normalized !== normalized ||
            summary.singleton !== singleton || summary.constant !== constant ||
            summary.observations !== observations) throw invalid();
    }

    function decode(buffer, expected) {
        if (!(buffer instanceof ArrayBuffer) || buffer.byteLength < 8) throw invalid();
        const reader = new DataView(buffer);
        const jsonEnd = 8 + reader.getUint32(4, true);
        const dataStart = align(jsonEnd, 8);
        if (reader.getUint32(0, false) !== 0x52543442 || dataStart > buffer.byteLength) throw invalid();
        let packet;
        try {
            const json = new TextDecoder("utf-8", {fatal: true}).decode(new Uint8Array(buffer, 8, jsonEnd - 8));
            packet = JSON.parse(json);
        } catch {
            throw invalid();
        }
        const names = expected.kind === "periodicity-fold" && expected.normalize
            ? fields[expected.kind].concat(cycleFields) : fields[expected.kind];
        if (!names || !object(packet) || packet.version !== 1 || packet.kind !== expected.kind ||
            packet.byte_order !== "little" || packet.layout !== "C" || packet.missing !== "nonfinite" ||
            !object(packet.data) || !Array.isArray(packet.arrays) || packet.arrays.length !== names.length) throw invalid();
        if (packet.dataset_id !== expected.datasetId || packet.revision !== expected.revision) {
            throw new Error("The dataset changed. Reload the workspace to retrieve its current data.");
        }
        const data = packet.data;
        const plans = [];
        let cursor = 0;
        for (const [index, entry] of packet.arrays.entries()) {
            const name = names[index];
            const mayUseFloat32 = name.startsWith("amplitude.") || name === "amplitude";
            if (!object(entry) || entry.name !== name || (entry.dtype !== "<f8" && !(mayUseFloat32 && entry.dtype === "<f4")) ||
                !Array.isArray(entry.shape) || entry.shape.length !== (packet.kind === "dynamic" && name === "amplitude" ? 2 : 1) ||
                !entry.shape.every(size => Number.isSafeInteger(size) && size > 0)) throw invalid();
            const Type = entry.dtype === "<f4" ? Float32Array : Float64Array;
            const [group, pol] = name.split(".");
            if (Object.hasOwn(data, group)) throw invalid();
            const bytes = Type.BYTES_PER_ELEMENT;
            const length = entry.shape.reduce((product, size) => product * size, 1);
            const offset = align(cursor, bytes);
            cursor = offset + length * bytes;
            if (entry.offset !== offset || !Number.isSafeInteger(cursor) || dataStart + cursor > buffer.byteLength) throw invalid();
            plans.push({Type, offset: dataStart + offset, length, shape: entry.shape, group, pol});
        }
        if (dataStart + cursor !== buffer.byteLength) throw invalid();

        const epochs = expected.observationIds;
        if (packet.kind !== "spectrum" && (!Array.isArray(data.observation_ids) ||
            data.observation_ids.length !== epochs.length ||
            !data.observation_ids.every((id, i) => id === epochs[i]))) throw invalid();
        if (["average", "diagnostics", "integrated", "physical-integrated"].includes(packet.kind) &&
            (data.epoch_range?.first?.id !== epochs[0] || data.epoch_range?.last?.id !== epochs.at(-1) ||
                data.epoch_range?.first_epoch !== expected.firstEpoch || data.epoch_range?.last_epoch !== expected.lastEpoch)) throw invalid();
        if (packet.kind === "dynamic") {
            if (data.polarization !== expected.polarization || plans[1].length !== epochs.length ||
                plans[2].shape[0] !== plans[0].length || plans[2].shape[1] !== epochs.length ||
                plans[3].length !== epochs.length || !Array.isArray(data.dimensions) ||
                data.dimensions.length !== 2 || data.dimensions[0] !== "velocity" ||
                data.dimensions[1] !== "observation") throw invalid();
        } else if (packet.kind === "native-map") {
            if (data.polarization !== expected.polarization || plans[1].length !== epochs.length ||
                plans[2].length !== plans[0].length || plans[3].length !== epochs.length ||
                !Array.isArray(data.channel_counts) || data.channel_counts.length !== epochs.length ||
                !data.channel_counts.every(count => Number.isSafeInteger(count) && count > 0) ||
                data.channel_counts.reduce((total, count) => total + count, 0) !== plans[0].length) throw invalid();
        } else if (packet.kind === "spectrum") {
            if (data.observation?.id !== expected.observationId ||
                plans.some(plan => plan.length !== plans[0].length)) throw invalid();
        } else if (packet.kind === "average") {
            if (plans.slice(0, 5).some(plan => plan.length !== plans[0].length) ||
                plans.slice(5).some(plan => plan.length !== 1)) throw invalid();
        } else if (packet.kind === "diagnostics") {
            if (plans.some(plan => plan.length !== epochs.length)) throw invalid();
        } else if (packet.kind === "integrated") {
            if (data.channel_bounds?.[0] !== expected.lower || data.channel_bounds?.[1] !== expected.upper ||
                data.sampled_channels?.[0] !== expected.lower + 1 || data.sampled_channels?.[1] !== expected.upper - 1 ||
                plans.some(plan => plan.length !== epochs.length)) throw invalid();
        } else if (packet.kind === "physical-integrated" || packet.kind === "velocity-average") {
            if (!Array.isArray(data.velocity_bounds) || data.velocity_bounds.length !== 2 ||
                data.velocity_bounds[0] !== expected.velocityMin || data.velocity_bounds[1] !== expected.velocityMax ||
                data.velocity_bounds_convention !== "inclusive native channel centers" ||
                plans.some(plan => plan.length !== epochs.length)) throw invalid();
            if (packet.kind === "physical-integrated") {
                const unit = data.amplitude_unit?.unit;
                if ((unit !== null && typeof unit !== "string") ||
                    data.integrated_unit !== (unit ? `${unit} km/s` : null) ||
                    data.operation !== "physical velocity integration" || !data.integration_method) throw invalid();
            } else if (data.operation !== "average over velocity") throw invalid();
        } else if (packet.kind === "physical-light") {
            if (data.requested_velocity !== expected.velocity || plans.some(plan => plan.length !== epochs.length)) throw invalid();
        } else if (packet.kind === "periodicity-search") {
            const used = plans[6].length;
            if (typeof data.search_id !== "string" || plans[0].length !== data.grid?.frequency_count ||
                plans[0].length < 2 || plans.slice(0, 6).some(plan => plan.length !== plans[0].length) ||
                used < 4 || used > epochs.length || plans.slice(6).some(plan => plan.length !== used) ||
                !Array.isArray(data.rejected) || used + data.rejected.length !== epochs.length) throw invalid();
        } else if (packet.kind === "periodicity-fold") {
            if (data.search_id !== expected.searchId || plans.some(plan => plan.length !== expected.usedCount) ||
                (expected.foldOptions && ["period_days", "phase_anchor_mjd", "phase_offset"].some(
                    key => data[key] !== expected.foldOptions[key]))) throw invalid();
        } else if (!Number.isSafeInteger(data.channel) || data.channel < 1 ||
                   data.requested_velocity !== expected.velocity || !Number.isFinite(data.selected_velocity) ||
                   plans.some(plan => plan.length !== epochs.length)) throw invalid();

        // All offsets, sizes, shapes and scientific identities are checked before any numerical view is made.
        for (const {Type, offset, length, group, pol} of plans) {
            let values;
            if (littleEndian) {
                values = new Type(buffer, offset, length);
            } else {
                const bytes = Type.BYTES_PER_ELEMENT;
                const read = bytes === 4 ? reader.getFloat32.bind(reader) : reader.getFloat64.bind(reader);
                values = new Type(length);
                for (let i = 0; i < length; i++) values[i] = read(offset + i * bytes, true);
            }
            if (pol) {
                if (!Object.hasOwn(data, group)) data[group] = {};
                data[group][pol] = values;
            } else {
                data[group] = values;
            }
        }
        if (packet.kind === "physical-integrated") checkIntegralSamples(data);
        if (packet.kind === "periodicity-fold") checkFold(data, expected);
        if (packet.kind === "periodicity-search") checkSearch(data, expected);
        return {...data, dataset_id: packet.dataset_id, revision: packet.revision};
    }

    async function read(endpoint, expected, signal, request = {}) {
        const response = await fetch(endpoint, {...request, signal, headers: {...request.headers, Accept: mediaType}});
        if (!response.ok) {
            const error = await response.json().catch(() => null);
            throw new Error(error?.error?.message || `The viewer request failed (HTTP ${response.status}). Try again.`);
        }
        if (response.headers.get("Content-Type")?.split(";")[0] !== mediaType) throw invalid();
        const packet = await response.arrayBuffer();
        signal?.throwIfAborted();
        return decode(packet, expected);
    }

    return {read, decode};
})();
