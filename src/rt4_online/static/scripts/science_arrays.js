"use strict";

const scienceArrays = (() => {
    const mediaType = "application/vnd.rt4.arrays";
    const polarizations = ["I", "V", "LHC", "RHC"];
    const profileLabels = {velocity_centroid: "Velocity centroid", fwhm: "FWHM", peak_velocity: "Peak velocity"};
    const amplitudes = polarizations.map(pol => `amplitude.${pol}`);
    const errors = polarizations.map(pol => `rms.${pol}`);
    const cycleFields = ["cycle_index", "cycle_min", "cycle_max", "cycle_range", "cycle_count",
        "normalized_value", "normalized_stored_uncertainty", "normalized_effective_uncertainty"];
    const intervalFields = ["mjd", "value", "lower", "upper", "sigma", "area", "area_error", "root1", "root2",
        "detections", "valid", "missing_left", "missing_right", "invalid_samples", "reversals", "retention",
        "adjacent", "modal_velocity", "rms", "peak_size", "set_size"];
    const intervalLabels = ["status", "effective", "reason", "provenance", "fieller"];
    const intervalMeta = [...intervalLabels, "peak_set_channels", "peak_channel_counts"];
    const fields = {
        "profile-interval": [...intervalFields, "peak_channel", "peak_count"],
        dynamic: ["velocity", "mjd", "amplitude", "color_rms"],
        "native-map": ["velocity", "mjd", "amplitude", "color_rms"],
        spectrum: ["velocity", ...amplitudes],
        light: ["mjd", ...amplitudes, ...errors],
        "physical-light": ["mjd", ...amplitudes, ...errors, "native_channel", "native_velocity"],
        "velocity-average": ["mjd", ...amplitudes, ...errors, "velocity_start", "velocity_end", "channel_count"],
        average: ["velocity", ...amplitudes, ...errors],
        diagnostics: ["mjd", ...errors, "tsys"],
        integrated: ["mjd", ...amplitudes, ...errors, "velocity_start", "velocity_end"],
        "physical-profile": ["mjd", "velocity_start", "velocity_end", "channel_count"],
        "physical-integrated": ["mjd", ...amplitudes, ...errors, "velocity_start", "velocity_end", "channel_count"],
        "periodicity-search": ["frequency", "period", "power", "fap", "ordinary_window", "weighted_window",
            "used_index", "effective_uncertainty", "weight"],
        "periodicity-fold": ["phase"],
    };
    const littleEndian = new Uint8Array(new Uint16Array([1]).buffer)[0] === 1;
    const align = (offset, bytes) => Math.ceil(offset / bytes) * bytes;
    const object = value => Boolean(value && typeof value === "object" && !Array.isArray(value));
    const invalid = () => new Error("The scientific array response is invalid. Reload the workspace to retry.");

    // One owner per packet. Circular arrays are borrowed views. Only the
    // renderer borrows the mutable full-map scratch across polarization changes.
    function circularSamples({LHC, RHC}, precision, counts, overrides = {}, points = {}) {
        const offsets = new Uint32Array(precision.length + 1);
        for (let i = 0; i < precision.length; i++) offsets[i + 1] = offsets[i] + (counts?.[i] ?? 1);
        if (!precision.every(n => n === 4 || n === 8) || offsets.at(-1) !== LHC.length ||
            LHC.length !== RHC.length || (precision.includes(8) && LHC instanceof Float32Array &&
                RHC instanceof Float32Array)) throw invalid();
        const Type = precision.includes(8) ? Float64Array : Float32Array;
        const direct = pol => pol === "LHC" ? LHC : pol === "RHC" ? RHC : null;
        let buffer, current;

        function stokes(pol, i, narrow, index) {
            const component = pol === "I" ? 0 : 1;
            if (points[index]) return points[index][component];
            let l = i, r = i;
            if (overrides[index]) {
                const [dl, dr] = overrides[index][component];
                const start = offsets[index], n = offsets[index + 1] - start;
                l = start + (i - start + dl) % n;
                r = start + (i - start + dr) % n;
            }
            const pair = pol === "I" ? LHC[l] + RHC[r] : RHC[r] - LHC[l];
            // NumPy rounds the pair before division, including overflow and subnormals.
            return narrow ? Math.fround(Math.fround(pair) / 2) : pair / 2;
        }

        function fill(out, start, end, pol, row) {
            const narrow = precision[row] === 4;
            for (let i = start, j = 0; i < end; i++, j++) out[j] = stokes(pol, i, narrow, row);
            return out;
        }

        function row(pol, index, first = 0, stop = offsets[index + 1] - offsets[index]) {
            const start = offsets[index] + first, end = offsets[index] + stop;
            return direct(pol)?.subarray(start, end) ?? fill(new Type(end - start), start, end, pol, index);
        }

        function values(pol) {
            if (!polarizations.includes(pol)) throw invalid();
            if (direct(pol)) return direct(pol);
            if (current !== pol) {
                buffer ??= new Type(LHC.length);
                for (let i = 0; i < precision.length; i++) {
                    const start = offsets[i], end = offsets[i + 1];
                    if (end === start + 1) buffer[start] = stokes(pol, start, precision[i] === 4, i);
                    else fill(buffer.subarray(start, end), start, end, pol, i);
                }
                current = pol;
            }
            return buffer;
        }

        function patch({index, shifts, stokes, mask}) {
            const start = offsets[index], end = offsets[index + 1];
            for (const [hand, delta] of [[LHC, shifts[0]], [RHC, shifts[1]]]) {
                const v = hand.subarray(start, end);
                if (delta) {
                    const prefix = v.slice(0, delta);
                    v.copyWithin(0, delta);
                    v.set(prefix, v.length - delta);
                }
                if (mask) {
                    v.fill(0, 0, mask);
                    v.fill(0, v.length - mask);
                }
            }
            if (stokes) overrides[index] = stokes;
            else delete overrides[index];
            if (current) fill(buffer.subarray(start, end), start, end, current, index);
        }

        return {row, values, offsets, patch,
            at(pol, index, channel = 0) {
                const i = offsets[index] + channel;
                return direct(pol)?.[i] ?? stokes(pol, i, precision[index] === 4, index);
            },
            get derivedBytes() { return buffer?.byteLength ?? 0; },
        };
    }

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
            if (count < 2 && data.amplitude && [...Object.values(data.amplitude), ...Object.values(data.rms)].some(
                values => Number.isFinite(values[i]))) throw invalid();
            if (data.profile) {
                const {velocity_centroid, peak_velocity, fwhm} = data.profile;
                const status = data.profile_status?.[i];
                const valid = status === "detected" || status === "signed_v";
                if (data.profile_status?.length !== data.mjd.length ||
                    !["detected", "signed_v", "below_5sigma", "missing_rms", "zero_signal", "unavailable"].includes(status) ||
                    (!valid && [velocity_centroid[i], peak_velocity[i], fwhm[i]].some(Number.isFinite)) ||
                    (valid && !Number.isFinite(data.profile.noise[i])) ||
                    (count < 2 && Number.isFinite(velocity_centroid[i])) ||
                    (Number.isFinite(peak_velocity[i]) && !(start <= peak_velocity[i] && peak_velocity[i] <= end)) ||
                    (Number.isFinite(fwhm[i]) && (count < 3 || fwhm[i] < 0 || fwhm[i] > end - start))) throw invalid();
            }
        }
    }

    function checkSearch(data, {source, integrationMethod}) {
        // A mean and an integral can have identical epochs, velocity bounds and undeclared units.
        const p = data.provenance;
        if (!source || p?.source_type !== source.source_type || p.polarization !== source.polarization ||
            p.amplitude_unit !== source.unit || !object(p.velocity_selection) ||
            Object.keys(p.velocity_selection).length !== Object.keys(source.velocity_selection).length ||
            Object.entries(source.velocity_selection).some(([key, value]) => p.velocity_selection[key] !== value)) throw invalid();
        if (source.observation_range && (p.observation_range?.first !== source.observation_range.first ||
            p.observation_range?.last !== source.observation_range.last)) throw invalid();
        if (source.source_type === "velocity_integral" &&
            (p.integration_model !== source.integration_model || p.integrated_unit !== source.unit || p.integration_method !== integrationMethod ||
             p.observation_range?.first !== source.observation_range.first ||
             p.observation_range?.last !== source.observation_range.last)) throw invalid();

        if (Object.hasOwn(profileLabels, source.source_type) &&
            (p.amplitude_unit !== "km/s" || p.uncertainty_model !== "unavailable" ||
             p.observation_range?.first !== source.observation_range.first ||
             p.observation_range?.last !== source.observation_range.last ||
             data.settings?.weighted !== false || data.settings?.calibration ||
             data.effective_uncertainty.some(Number.isFinite))) throw invalid();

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
        if (Object.hasOwn(profileLabels, expected.source?.source_type) && expected.normalize &&
            [data.normalized_stored_uncertainty, data.normalized_effective_uncertainty].some(
                array => array.some(Number.isFinite))) throw invalid();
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
        let names = expected.kind === "periodicity-fold" && expected.normalize
            ? fields[expected.kind].concat(cycleFields) : fields[expected.kind];
        const {circular, resultPol, profile} = expected;
        if (circular) {
            names = expected.kind === "native-map" ? ["velocity", "mjd", "amplitude.LHC", "amplitude.RHC",
                ...polarizations.map(pol => `color_rms.${pol}`), ...errors]
                : names.filter(name => !["amplitude.I", "amplitude.V"].includes(name));
        }
        if (resultPol) names = names.filter(name => !amplitudes.includes(name) || name === `amplitude.${resultPol}`);
        if (expected.models) names = names.concat(["independent", "hanning", "channel_rms"]
            .flatMap(key => polarizations.map(pol => `${key}.${pol}`)));
        if (profile) names = names.concat([...Object.keys(profileLabels), "peak_flux", "noise"].map(key => `profile.${key}`));
        if (!names || !object(packet) || packet.version !== 1 || packet.kind !== expected.kind ||
            packet.byte_order !== "little" || packet.layout !== "C" || packet.missing !== "nonfinite" ||
            !object(packet.data) || !Array.isArray(packet.arrays) || packet.arrays.length !== names.length) throw invalid();
        if (packet.dataset_id !== expected.datasetId || packet.revision !== expected.revision) {
            throw new Error("The dataset changed. Reload the workspace to retrieve its current data.");
        }
        const data = packet.data;
        if (data.transport !== (circular ? "circular" : undefined) || data.result_pol !== resultPol ||
            data.profile_pol !== profile || (profile && data.profile_unit !== "km/s") ||
            Object.hasOwn(data, "profile") || Object.hasOwn(data, "samples")) throw invalid();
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
        if (["average", "diagnostics", "integrated", "physical-integrated", "physical-profile"].includes(packet.kind) &&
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
                plans.slice(2, circular ? 4 : 3).some(plan => plan.length !== plans[0].length) ||
                plans.slice(circular ? 4 : 3).some(plan => plan.length !== epochs.length) ||
                !Array.isArray(data.channel_counts) || data.channel_counts.length !== epochs.length ||
                !data.channel_counts.every(count => Number.isSafeInteger(count) && count > 0) ||
                data.channel_counts.reduce((total, count) => total + count, 0) !== plans[0].length) throw invalid();
        } else if (packet.kind === "spectrum") {
            if (data.observation?.id !== expected.observationId ||
                plans.some(plan => plan.length !== plans[0].length)) throw invalid();
        } else if (packet.kind === "average") {
            if (plans.some(plan => plan.length !== (plan.group === "rms" ? 1 : plans[0].length))) throw invalid();
        } else if (packet.kind === "profile-interval") {
            const p = expected.params;
            if (data.unit !== "km/s" || data.parameter !== p.interval || data.polarization !== p.profile ||
                data.method !== p.method || data.draws !== p.draws || data.seed !== p.seed || data.level !== p.level ||
                data.requested !== p.integration_model || data.velocity_bounds?.[0] !== p.velocity_min ||
                data.velocity_bounds?.[1] !== p.velocity_max ||
                plans.slice(0, -2).some(plan => plan.length !== epochs.length) ||
                plans.at(-1).length !== plans.at(-2).length ||
                intervalLabels.some(k => !Array.isArray(data[k]) || data[k].length !== epochs.length ||
                    data[k].some(v => typeof v !== "string"))) throw invalid();
        } else if (packet.kind === "diagnostics") {
            if (plans.some(plan => plan.length !== epochs.length)) throw invalid();
        } else if (packet.kind === "integrated") {
            if (data.channel_bounds?.[0] !== expected.lower || data.channel_bounds?.[1] !== expected.upper ||
                data.sampled_channels?.[0] !== expected.lower || data.sampled_channels?.[1] !== expected.upper ||
                plans.some(plan => plan.length !== epochs.length)) throw invalid();
        } else if (["physical-integrated", "physical-profile", "velocity-average"].includes(packet.kind)) {
            if (!Array.isArray(data.velocity_bounds) || data.velocity_bounds.length !== 2 ||
                data.velocity_bounds[0] !== expected.velocityMin || data.velocity_bounds[1] !== expected.velocityMax ||
                data.velocity_bounds_convention !== "inclusive native channel centers" ||
                plans.some(plan => plan.length !== epochs.length)) throw invalid();
            if (packet.kind === "physical-integrated") {
                const unit = data.amplitude_unit?.unit;
                if ((unit !== null && typeof unit !== "string") ||
                    data.integrated_unit !== (unit ? `${unit} km/s` : null) ||
                    data.operation !== "physical velocity integration" || !data.integration_method) throw invalid();
            } else if (packet.kind === "physical-profile") {
                if (!profile || data.operation !== "profile diagnostics" || data.rms || data.amplitude) throw invalid();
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
        if (circular) {
            const spectrum = packet.kind === "spectrum";
            if (!Array.isArray(data.stokes_bytes) || data.stokes_bytes.length !== (spectrum ? 1 : epochs.length))
                throw invalid();
            data.samples = circularSamples(data.amplitude, data.stokes_bytes, spectrum ? [data.velocity.length] : data.channel_counts,
                data.stokes_offsets, data.stokes_points);
        }
        if (["physical-integrated", "physical-profile"].includes(packet.kind)) checkIntegralSamples(data);
        if (packet.kind === "profile-interval") {
            let at = 0;
            data.peak_set_channels = [];
            data.peak_channel_counts = [];
            for (let i = 0; i < epochs.length; i++) {
                const n = data.peak_size[i], size = data.set_size[i];
                if (!Number.isSafeInteger(n) || !Number.isSafeInteger(size) || size < 0 || size > n ||
                    at + n > data.peak_channel.length || n > data.draws) throw invalid();
                const channels = [], counts = [];
                let total = 0;
                for (let j = 0; j < n; j++, at++) {
                    const ch = data.peak_channel[at], count = data.peak_count[at];
                    if (!Number.isSafeInteger(ch) || ch < 1 || !Number.isSafeInteger(count) || count < 1) throw invalid();
                    if (j < size) channels.push(ch);
                    counts.push(ch + "=" + count);
                    total += count;
                }
                if (n && total !== data.detections[i]) throw invalid();
                data.peak_set_channels.push(channels.join("|"));
                data.peak_channel_counts.push(counts.join("|"));
            }
            if (Math.max(1, at) !== data.peak_channel.length) throw invalid();
        }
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

    function values(data, pol, operation) {
        if (Object.hasOwn(profileLabels, operation)) return data.profile[operation];
        return data.samples ? data.samples.values(pol) : data.amplitude[pol];
    }

    function compareNative(data, pol, requested, edgeChannels) {
        const {velocity, amplitude_unit: label} = data;
        const unit = label.unit ?? [label.status ?? "Unknown", ...label.declared].join(" ");
        const index = plotGeometry.nativeChannel(velocity, requested);
        if (index < 0) return {unit, reason: "Outside coverage"};
        const actual = velocity[index];
        const sample = {unit, actual, channel: index + 1, delta: actual - requested};
        if (index < edgeChannels || index >= velocity.length - edgeChannels) {
            return {...sample, reason: "Edge zeroed"};
        }
        const amplitude = values(data, pol)[index];
        return Number.isFinite(amplitude) ? {...sample, amplitude} : {...sample, reason: "Non-finite sample"};
    }

    return {read, decode, intervalFields, intervalMeta, values, circularSamples, profileLabels, compareNative};
})();
