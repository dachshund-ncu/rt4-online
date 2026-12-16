"use strict";

function bindPeriodicity(signal) {
    const get = name => document.getElementById(`periodicity-${name}`);
    const dialog = get("dialog");
    const searchForm = get("search");
    const foldForm = get("fold-controls");
    const searchInput = searchForm.elements;
    const foldInput = foldForm.elements;
    const compute = searchForm.querySelector("[type=submit]");
    const status = get("status");
    const foldStatus = get("fold-status");
    const peakSelect = get("peak");
    const weightedWindow = get("weighted-window");
    const results = get("results");
    const foldDownload = dialog.querySelector('[data-periodicity-download="folded-curve"]');
    const csrf = document.querySelector('input[name="csrf"]').value;
    const headers = {"Content-Type": "application/json", "X-CSRF-Token": csrf};
    const post = data => ({method: "POST", headers, body: JSON.stringify(data)});
    const on = (target, type, listener) => target.addEventListener(type, listener, {signal});
    const periodAxis = {title: "Period (days)"};
    const format = value => Number.isFinite(value) ? Number(value.toPrecision(6)) : "unavailable";
    const reasons = {
        duplicate_mjd: "Duplicate MJD",
        invalid_amplitude: "Amplitude unavailable",
        invalid_uncertainty: "Uncertainty unavailable or nonpositive",
        invalid_timestamp: "Timestamp unavailable",
        outside_interval: "Outside time interval",
    };
    let active;

    function close() {
        if (!active) return;
        const {controller, endpoint, charts} = active;
        active = null;
        controller.abort();
        for (const [key, chart] of Object.entries(charts ?? {})) {
            chart.dispose();
            get(key).scientificPlot = null;
        }
        if (endpoint) fetch(endpoint, {method: "DELETE", headers, keepalive: true}).catch(() => {});
    }

    async function open({data, polarization, name}, dataset) {
        close();
        searchForm.reset();
        foldForm.reset();
        searchInput.calibration_percent.disabled = true;
        compute.disabled = true;
        results.hidden = true;
        get("trace").textContent = name;
        status.textContent = "Reading collected trace…";
        foldStatus.textContent = "";
        const controller = new AbortController();
        const requestSignal = controller.signal;
        const source = {
            label: name, polarization, unit: data.amplitude_unit.unit,
            velocity_selection: data.velocity_bounds ?
                {velocity_min: data.velocity_bounds[0], velocity_max: data.velocity_bounds[1]} :
                {velocity: data.requested_velocity},
            observation_ids: data.observation_ids.slice(), mjd: Array.from(data.mjd),
            amplitude: Array.from(data.amplitude[polarization]), rms: Array.from(data.rms[polarization]),
        };
        const sampled = Object.fromEntries(
            ["native_velocity", "native_channel", "velocity_start", "velocity_end", "channel_count"]
                .map(key => [key, data[key]?.slice()]));
        const state = active = {
            controller, source, sampled,
            observations: dataset.observations,
            expected: {datasetId: dataset.dataset_id, revision: dataset.revision, observationIds: source.observation_ids},
        };
        dialog.showModal();
        try {
            const response = await fetch(dataset.periodicity_url, {...post(source), signal: requestSignal});
            const snapshot = await response.json();
            if (!response.ok) throw new Error(snapshot.error?.message ?? "The collected trace could not be opened.");
            if (requestSignal.aborted) return;
            if (snapshot.dataset_id !== state.expected.datasetId || snapshot.revision !== state.expected.revision) {
                throw new Error("The dataset changed. Reopen the trace in the current workspace.");
            }
            state.endpoint = `${dataset.periodicity_url}/${encodeURIComponent(snapshot.snapshot_id)}`;
            for (const [key, value] of Object.entries(snapshot.defaults)) searchInput[key].value = value;
            compute.disabled = false;
            status.textContent = "";
        } catch (error) {
            if (!requestSignal.aborted) status.textContent = error.message;
        }
    }

    function excludedRows() {
        const {search, observations, source} = active;
        const list = get("exclusions");
        const rows = document.createDocumentFragment();
        for (const row of search.rejected) {
            const {filename, id, mjd} = observations[row.source_index];
            const duplicate = row.duplicate_of === null ? "" : ` (kept ${source.observation_ids[search.used_index[row.duplicate_of]]})`;
            const item = document.createElement("li");
            item.textContent = `${filename} · ${id} · ${mjd} MJD UTC · ${reasons[row.reason]}${duplicate}`;
            rows.append(item);
        }
        if (!rows.hasChildNodes()) {
            const item = document.createElement("li");
            item.textContent = "All rows used.";
            rows.append(item);
        }
        list.replaceChildren(rows);
    }

    function initCharts(state) {
        if (state.charts) return;
        const error = failure => { status.textContent = failure.message; };
        const charts = state.charts = {};
        for (const [key, linked] of [["gls", "window"], ["window", "gls"], ["fold", null]]) {
            const node = get(key);
            charts[key] = node.scientificPlot = new LinePlot(node, {
                error,
                change: (frame, axes) => {
                    if (linked && axes.includes("x")) charts[linked].frame.setRange({x: frame.range.x});
                },
            });
        }
    }

    function drawSearch(chart, x, y, label, name, color) {
        chart.setData([{name, x, y: y.slice().reverse(), color, connected: true, xLabel: "Period (days)", valueLabel: label}],
            {x: periodAxis, y: {title: label}}, false, {range: [x[0], x.at(-1)]});
    }

    function drawWindow(state) {
        const weighted = weightedWindow.checked;
        drawSearch(state.charts.window, state.periods, weighted ? state.search.weighted_window : state.search.ordinary_window,
            "Window power", weighted ? "Weighted window" : "Ordinary window", "#9164bf");
    }

    function showSearch(state) {
        const {search} = state;
        results.hidden = false;
        initCharts(state);
        state.periods = search.period.slice().reverse();
        drawSearch(state.charts.gls, state.periods, search.power, "GLS power", "GLS periodogram", "#467fbd");
        weightedWindow.checked = false;
        weightedWindow.disabled = !search.settings.weighted;
        drawWindow(state);
        state.charts.gls.frame.reset();
        state.charts.window.frame.reset();

        get("row-summary").textContent = `${search.used_index.length} of ${state.source.mjd.length} rows used`;
        get("rows").open = false;
        get("exclusions").replaceChildren();
        const options = search.peaks.map((peak, i) => new Option(
            `${format(peak.period)} d · power ${format(peak.power)} · FAP ${format(peak.fap)}`, String(i)));
        peakSelect.replaceChildren(new Option("Manual period", ""), ...options);
        if (options.length) peakSelect.value = "0";
        foldInput.period_days.value = search.peaks[0]?.period ?? search.period[0];
        if (!state.phaseAnchorEdited) foldInput.phase_anchor_mjd.value = search.phase_anchor_mjd;
        state.fold = null;
        state.charts.fold.setData([], {x: {title: "Phase (cycles)"}, y: {title: "Amplitude"}}, false, {range: [0, 1]});
        state.charts.fold.frame.reset();
        foldDownload.disabled = true;
    }

    on(searchForm, "submit", async event => {
        event.preventDefault();
        const state = active;
        if (!state?.endpoint || compute.disabled) return;
        const requestSignal = state.controller.signal;
        compute.disabled = true;
        status.textContent = "Computing periodogram and spectral window…";
        const options = {
            minimum_period_days: searchInput.minimum_period_days.valueAsNumber,
            maximum_period_days: searchInput.maximum_period_days.valueAsNumber,
            samples_per_peak: searchInput.samples_per_peak.valueAsNumber,
            weighted: searchInput.weighted.checked,
            calibration: searchInput.calibration.checked,
            calibration_fraction: searchInput.calibration.checked ? searchInput.calibration_percent.valueAsNumber / 100 : .1,
        };
        try {
            const search = await scienceArrays.read(`${state.endpoint}/search`, {...state.expected, kind: "periodicity-search"},
                requestSignal, post(options));
            if (requestSignal.aborted) return;
            state.foldRequest?.abort();
            state.search = search;
            showSearch(state);
            status.textContent = `${search.frequency.length} trials · ${search.settings.weighted ? "Weighted" : "Unweighted"} · ` +
                (search.fap.some(Number.isFinite) ? "Approximate Baluev FAP" : "FAP unavailable");
            await refold();
        } catch (error) {
            if (!requestSignal.aborted) status.textContent = error.message;
        } finally {
            if (!requestSignal.aborted) compute.disabled = false;
        }
    });

    function drawFold(state) {
        const {search, fold, source} = state;
        const order = Array.from(fold.phase.keys()).sort((a, b) => fold.phase[a] - fold.phase[b]);
        const unit = search.provenance.amplitude_unit;
        state.charts.fold.setData([{
            name: search.provenance.curve_label, color: "#bf497a", points: true, connected: false,
            x: order.map(i => fold.phase[i]),
            y: order.map(i => source.amplitude[search.used_index[i]]),
            error: order.map(i => search.effective_uncertainty[i]), xLabel: "Phase (cycles)",
            errorLabel: search.settings.calibration ? "RMS with calibration uncertainty" : "Stored RMS",
            sampleDetails: i => `Time: ${source.mjd[search.used_index[order[i]]]} MJD UTC`,
        }], {x: {title: "Phase (cycles)"}, y: {title: unit ? `Amplitude (${unit})` : "Amplitude"}},
        false, {range: [0, 1]});
    }

    async function refold() {
        const state = active;
        if (!state?.search || !foldForm.reportValidity()) return;
        state.foldRequest?.abort();
        const controller = state.foldRequest = new AbortController();
        const requestSignal = AbortSignal.any([state.controller.signal, controller.signal]);
        const expected = {...state.expected, kind: "periodicity-fold", searchId: state.search.search_id,
            usedCount: state.search.used_index.length};
        const options = {
            period_days: foldInput.period_days.valueAsNumber, phase_anchor_mjd: foldInput.phase_anchor_mjd.valueAsNumber,
            phase_offset: foldInput.phase_offset.valueAsNumber, search_id: expected.searchId,
        };
        foldDownload.disabled = true;
        foldStatus.textContent = "Folding…";
        try {
            const fold = await scienceArrays.read(`${state.endpoint}/fold`, expected, requestSignal, post(options));
            if (requestSignal.aborted) return;
            state.fold = fold;
            drawFold(state);
            foldStatus.textContent = `${format(fold.period_days)} days · Phase zero at UTC MJD ${fold.phase_reference_mjd}`;
        } catch (error) {
            if (!requestSignal.aborted) foldStatus.textContent = error.message;
        } finally {
            if (!requestSignal.aborted) foldDownload.disabled = !state.fold;
        }
    }

    on(get("rows"), "toggle", () => { if (get("rows").open && active?.search) excludedRows(); });
    on(weightedWindow, "change", () => drawWindow(active));
    on(searchInput.calibration, "change", () => {
        searchInput.calibration_percent.disabled = !searchInput.calibration.checked;
    });
    on(foldForm, "submit", event => { event.preventDefault(); refold(); });
    on(peakSelect, "change", () => {
        if (peakSelect.value !== "") {
            foldInput.period_days.value = active.search.peaks[Number(peakSelect.value)].period;
            refold();
        }
    });
    on(foldInput.period_days, "change", () => { peakSelect.value = ""; refold(); });
    on(foldInput.phase_anchor_mjd, "change", () => {
        if (!Number.isFinite(foldInput.phase_anchor_mjd.valueAsNumber)) return;
        active.phaseAnchorEdited = true;
        foldInput.phase_offset.value = 0;
        refold();
    });
    on(foldInput.phase_offset, "change", refold);
    on(dialog, "close", () => { if (!dialog.open) close(); });
    on(document.getElementById("close-periodicity"), "click", () => dialog.close());
    signal.addEventListener("abort", close, {once: true});
    dialog.querySelectorAll("[data-periodicity-download]").forEach(button => on(button, "click", () => {
        exportPeriodicity(button.dataset.periodicityDownload, active, weightedWindow.checked);
    }));
    return {open};
}

function exportPeriodicity(kind, {search, fold, source, sampled}, weightedWindow) {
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
        rows.push("observation_id,mjd_utc,status,exclusion_reason,retained_observation_id,phase,amplitude,stored_rms,effective_uncertainty,weight,sampled_velocity_min_km_s,sampled_velocity_max_km_s,channel_count,native_channel\n");
        source.observation_ids.forEach((id, i) => {
            const index = positions.get(i);
            const exclusion = exclusions.get(i);
            const retained = exclusion?.duplicate_of != null ? source.observation_ids[search.used_index[exclusion.duplicate_of]] : "";
            const native = sampled.native_velocity?.[i];
            rows.push(csv([id, source.mjd[i], exclusion ? "excluded" : "used", exclusion?.reason ?? "", retained,
                number(fold.phase[index]), number(source.amplitude[i]), number(source.rms[i]),
                number(search.effective_uncertainty[index]), number(search.weight[index]),
                number(sampled.velocity_start?.[i] ?? native), number(sampled.velocity_end?.[i] ?? native),
                sampled.channel_count?.[i] ?? Number(Number.isFinite(native)), number(sampled.native_channel?.[i])]));
        });
    }
    const comments = Object.entries(metadata).map(([key, value]) => `# ${key}: ${JSON.stringify(value)}\n`);
    const url = URL.createObjectURL(new Blob([...comments, ...rows], {type: "text/csv;charset=utf-8"}));
    const link = document.createElement("a");
    link.href = url;
    link.download = `rt4-${kind}.csv`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
}
