"use strict";

function periodicityCsv(kind, {search, fold, source, sampled, observations}, weightedWindow) {
    const metadata = {
        dataset_id: search.dataset_id, revision: search.revision, search_id: search.search_id,
        ...search.provenance, ...search.grid,
        ...search.settings, row_statistics: search.statistics, default_phase_anchor_mjd: search.phase_anchor_mjd,
    };
    const number = value => Number.isFinite(value) ? String(value) : "nan";
    const csv = values => values.join(",") + "\n";
    const rows = [];
    if (kind === "periodogram") {
        Object.assign(metadata, {normalization: search.normalization, fap_method: search.fap_method});
        rows.push("frequency_day^-1,period_days,GLS_standard_power,Baluev_FAP\n");
        search.frequency.forEach((value, i) => rows.push(csv([value, search.period[i], number(search.power[i]), number(search.fap[i])])));
    } else if (kind === "spectral-window") {
        metadata.window_weighting = weightedWindow ? "normalized_GLS_weights" : "equal";
        const window = weightedWindow ? search.weighted_window : search.ordinary_window;
        rows.push("frequency_day^-1,period_days,window_power\n");
        search.frequency.forEach((value, i) => rows.push(csv([value, search.period[i], number(window[i])])));
    } else {
        for (const key of ["period_days", "phase_anchor_mjd", "phase_offset", "phase_reference_mjd"]) metadata[key] = fold[key];
        const positions = new Map(Array.from(search.used_index, (sourceIndex, i) => [sourceIndex, i]));
        const exclusions = new Map(search.rejected.map(row => [row.source_index, row]));
        const normalized = Boolean(fold.cycle_summary);
        if (normalized) Object.assign(metadata, {
            cycle_normalization: "dimensionless (value-min)/(max-min) per observed cycle",
            cycle_boundary: "[anchor+k*period, anchor+(k+1)*period), before display offset",
            degenerate_cycles: "singleton or constant gives unavailable normalized fields",
            normalized_uncertainty: "physical uncertainty divided by observed range, extrema treated as fixed",
            cycle_summary: fold.cycle_summary,
        });
        const fields = ["cycle_index", "cycle_min", "cycle_max", "cycle_range", "cycle_count",
            "normalized_value", "normalized_stored_uncertainty", "normalized_effective_uncertainty"];
        const extra = normalized ? ",source_index,observation_number," + fields.join(",") +
            ",normalization_status,normalization_reason" : "";
        rows.push("observation_id,mjd_utc,status,exclusion_reason,retained_observation_id,phase,amplitude,stored_rms,effective_uncertainty,weight,sampled_velocity_min_km_s,sampled_velocity_max_km_s,channel_count,native_channel,rest_frequency_hz" + extra + "\n");
        source.observation_ids.forEach((id, i) => {
            const index = positions.get(i);
            const exclusion = exclusions.get(i);
            const retained = exclusion?.duplicate_of != null ? source.observation_ids[search.used_index[exclusion.duplicate_of]] : "";
            const native = sampled.native_velocity?.[i];
            const reason = exclusion ? "excluded" : !normalized || Number.isFinite(fold.normalized_value[index])
                ? "" : fold.cycle_count[index] === 1 ? "singleton" : "constant";
            const cycle = normalized ? [i, (search.provenance.first_epoch ?? 1) + i,
                ...fields.map(key => number(fold[key][index])), reason ? "unavailable" : "normalized", reason] : [];
            rows.push(csv([id, source.mjd[i], exclusion ? "excluded" : "used", exclusion?.reason ?? "", retained,
                number(fold.phase[index]), number(source.amplitude[i]), number(source.rms[i]),
                number(search.effective_uncertainty[index]), number(search.weight[index]),
                number(sampled.velocity_start?.[i] ?? native), number(sampled.velocity_end?.[i] ?? native),
                sampled.channel_count?.[i] ?? Number(Number.isFinite(native)), number(sampled.native_channel?.[i]),
                number(observations?.[i]?.rest_frequency_hz), ...cycle]));
        });
    }
    const comments = Object.entries(metadata).map(([key, value]) => `# ${key}: ${JSON.stringify(value)}\n`);
    return [...comments, ...rows].join("");
}

function downloadPeriodicity(state, weightedWindow) {
    const kinds = ["periodogram", "spectral-window", "folded-curve"];
    const files = kinds.map(kind => [`rt4-${kind}.csv`, periodicityCsv(kind, state, weightedWindow)]);
    const url = URL.createObjectURL(periodicityZip(files));
    const link = document.createElement("a");
    link.href = url;
    const {source_type, polarization} = state.source;
    const {first_epoch, last_epoch} = state.search.provenance;
    const suffix = state.subset ? `_epochs_${first_epoch}_to_${last_epoch}` : "";
    link.download = Object.hasOwn(scienceArrays.profileLabels, source_type)
        ? `rt4-${source_type}-${polarization}-${state.search.search_id}.zip` : `rt4-periodicity${suffix}.zip`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// ZIP32 with stored members. The three CSVs are bounded by the trial and snapshot sizes.
function periodicityZip(files) {
    const encoder = new TextEncoder();
    const crcTable = Uint32Array.from({length: 256}, (_, value) => {
        for (let bit = 0; bit < 8; bit++) {
            value = (value >>> 1) ^ (value & 1 ? 0xedb88320 : 0);
        }
        return value;
    });
    const members = [];
    const directory = [];
    let offset = 0;
    let directorySize = 0;
    for (const [filename, csv] of files) {
        const name = encoder.encode(filename);
        const data = encoder.encode(csv);
        let crc = 0xffffffff;
        for (const byte of data) crc = (crc >>> 8) ^ crcTable[(crc ^ byte) & 0xff];

        const local = new DataView(new ArrayBuffer(30));
        local.setUint32(0, 0x04034b50, true);
        local.setUint16(4, 20, true);   // Version needed to extract.
        local.setUint16(12, 0x21, true); // DOS date, 1980-01-01.
        local.setUint32(14, crc ^ 0xffffffff, true);
        local.setUint32(18, data.length, true);
        local.setUint32(22, data.length, true);
        local.setUint16(26, name.length, true);
        members.push(local.buffer, name, data);

        const central = new DataView(new ArrayBuffer(46));
        central.setUint32(0, 0x02014b50, true);
        central.setUint16(4, 20, true); // Version that created the archive.
        // Version needed, flags, method, timestamp, CRC, sizes and name length.
        new Uint8Array(central.buffer).set(new Uint8Array(local.buffer, 4, 24), 6);
        central.setUint32(42, offset, true);
        directory.push(central.buffer, name);
        offset += local.byteLength + name.length + data.length;
        directorySize += central.byteLength + name.length;
    }
    const end = new DataView(new ArrayBuffer(22));
    end.setUint32(0, 0x06054b50, true);
    end.setUint16(8, files.length, true);
    end.setUint16(10, files.length, true);
    end.setUint32(12, directorySize, true);
    end.setUint32(16, offset, true);
    return new Blob([...members, ...directory, end.buffer], {type: "application/zip"});
}
