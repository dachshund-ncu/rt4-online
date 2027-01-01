"use strict";

function bindPeriodicity(signal, selectedTrace) {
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
    const offsetSlider = get("offset-slider");
    const normalize = get("normalize-each-cycle");
    const twoCycles = get("two-cycles");
    const results = get("results");
    const exportButton = get("export");
    const expand = get("expand");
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

    on(document, "viewer-theme", () => {
        for (const chart of Object.values(active?.charts ?? {})) chart.frame.schedule();
    });

    function release(endpoint) {
        fetch(endpoint, {method: "DELETE", headers, keepalive: true}).catch(() => {});
    }

    function setExpanded(value) {
        dialog.toggleAttribute("data-expanded", value);
        expand.setAttribute("aria-pressed", value);
        expand.textContent = value ? "Show all plots" : "Expand phase";
        get("body").scrollTop = 0;
    }
    on(expand, "click", () => setExpanded(!dialog.hasAttribute("data-expanded")));

    function close() {
        setExpanded(false);
        expand.disabled = true;
        if (!active) return;
        const {controller, endpoint, charts, foldTimer} = active;
        active = null;
        clearTimeout(foldTimer);
        controller.abort();
        results.hidden = true;
        compute.disabled = exportButton.disabled = true;
        get("trace").textContent = "";
        peakSelect.replaceChildren();
        get("exclusions").replaceChildren();
        get("row-summary").textContent = "";
        status.textContent = foldStatus.textContent = "";
        for (const [key, chart] of Object.entries(charts ?? {})) {
            chart.dispose();
            get(key).scientificPlot = null;
        }
        if (endpoint) release(endpoint);
    }

    function invalidate(removed) {
        if (!active || (removed && !removed.has(active.uid))) return;
        close();
        dialog.close();
    }

    async function open({uid, data, polarization, name, detail, operation}, dataset) {
        close();
        searchForm.reset();
        foldForm.reset();
        searchInput.calibration_percent.disabled = true;
        compute.disabled = exportButton.disabled = true;
        results.hidden = true;
        get("trace").textContent = name;
        get("trace").title = detail;
        status.textContent = "Reading collected trace…";
        foldStatus.textContent = "";
        const controller = new AbortController();
        const requestSignal = controller.signal;
        const integral = operation === "velocity_integral";
        const diagnostic = Object.hasOwn(scienceArrays.profileLabels, operation);
        for (const field of [searchInput.weighted, searchInput.calibration]) {
            field.disabled = diagnostic;
            if (diagnostic) field.checked = false;
        }
        if (diagnostic) get("trace").textContent += " · Unweighted (uncertainty unavailable)";
        const start = dataset.observations.findIndex(row => row.id === data.observation_ids[0]);
        const source = {
            label: detail, polarization, source_type: operation,
            ...(integral ? {integration_model: data.integration_model} : {}),
            unit: diagnostic ? "km/s" : integral ? data.integrated_unit : data.amplitude_unit.unit,
            observation_range: {first: data.observation_ids[0], last: data.observation_ids.at(-1)},
            velocity_selection: operation === "single_velocity" ? {velocity: data.requested_velocity} :
                {velocity_min: data.velocity_bounds[0], velocity_max: data.velocity_bounds[1]},
            observation_ids: data.observation_ids.slice(), mjd: Array.from(data.mjd),
            amplitude: Array.from(scienceArrays.values(data, polarization, operation)),
            rms: diagnostic ? Array(data.mjd.length).fill(null) : Array.from(data.rms[polarization]),
        };
        const sampled = Object.fromEntries(
            ["native_velocity", "native_channel", "velocity_start", "velocity_end", "channel_count"]
                .map(key => [key, data[key]?.slice()]));
        const state = active = {
            uid, controller, source, sampled, name,
            subset: data.observation_ids.length !== dataset.observations.length,
            observations: dataset.observations.slice(start, start + data.observation_ids.length),
            expected: {datasetId: dataset.dataset_id, revision: dataset.revision, observationIds: source.observation_ids,
                source, integrationMethod: data.integration_method},
        };
        dialog.showModal();
        try {
            // Read the creation receipt even after cancellation so we can release its server ID.
            const response = await fetch(dataset.periodicity_url, post(source));
            const snapshot = await response.json();
            if (!response.ok) throw new Error(snapshot.error?.message ?? "The collected trace could not be opened.");
            if (snapshot.dataset_id !== state.expected.datasetId || snapshot.revision !== state.expected.revision) {
                throw new Error("The dataset changed. Reopen the trace in the current workspace.");
            }
            state.endpoint = `${dataset.periodicity_url}/${encodeURIComponent(snapshot.snapshot_id)}`;
            if (requestSignal.aborted) return release(state.endpoint);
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
                clickX: key === "gls" ? clickTrial : undefined,
                overlay: linked ? (frame, ink) => drawPeriodMarker(frame, ink, state.period) : undefined,
                change: (frame, axes) => {
                    if (linked && axes.includes("x")) charts[linked].frame.setRange({x: frame.range.x});
                },
            });
        }
    }

    function clickTrial(period) {
        const grid = active.periods;
        const right = plotGeometry.boundary(grid, period);
        const left = Math.max(0, right - 1);
        const index = right < grid.length && grid[right] - period < period - grid[left] ? right : left;
        setPeriod(grid[index]);
    }

    function drawPeriodMarker(frame, ink, period) {
        const [low, high] = frame.range.x;
        if (!(period >= low && period <= high)) return;
        const x = frame.x.toPixel(period);
        ink.save();
        ink.strokeStyle = frame.colors.foreground;
        ink.lineWidth = 1.5;
        ink.setLineDash([5, 3]);
        ink.beginPath();
        ink.moveTo(x, frame.rect.top);
        ink.lineTo(x, frame.rect.bottom);
        ink.stroke();
        ink.restore();
    }

    function drawSearch(chart, x, y, label, name, color) {
        chart.setData([{name, x, y: y.slice().reverse(), color, connected: true, xLabel: "Period (days)", valueLabel: label}],
            {x: periodAxis, y: {title: label}}, false, {range: [x[0], x.at(-1)]});
    }

    function drawWindow(state) {
        const weighted = state.weightedWindow = weightedWindow.checked;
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
        peakSelect.replaceChildren(new Option("Other period", ""), ...options);
        foldInput.period_days.value = search.peaks[0]?.period ?? search.period[0];
        if (!state.phaseAnchorEdited) foldInput.phase_anchor_mjd.value = search.phase_anchor_mjd;
        state.anchor = foldInput.phase_anchor_mjd.value;
        state.charts.fold.setData([], {x: {title: "Phase (cycles)"}, y: {title: "Amplitude"}}, false, {range: [0, 1]});
        state.charts.fold.frame.reset();
        expand.disabled = exportButton.disabled = true;
    }

    function matches(options, result) {
        return options && result && Object.entries(options).every(([key, value]) => result[key] === value);
    }

    function searchOptions() {
        if (!searchForm.checkValidity()) return null;
        const options = {
            minimum_period_days: Number(searchInput.minimum_period_days.value),
            maximum_period_days: Number(searchInput.maximum_period_days.value),
            samples_per_peak: Number(searchInput.samples_per_peak.value),
            weighted: searchInput.weighted.checked,
            calibration: searchInput.calibration.checked,
            calibration_fraction: searchInput.calibration.checked ? Number(searchInput.calibration_percent.value) / 100 : .1,
        };
        return options.minimum_period_days > 0 && options.maximum_period_days > options.minimum_period_days &&
            options.samples_per_peak > 0 ? options : null;
    }

    function currentSearch(state, search) {
        return selectedTrace() === state.uid && search.provenance.curve_label === state.source.label &&
            matches(searchOptions(), {...search.grid, ...search.settings});
    }

    function clearSearch(state) {
        state.searchRequest?.abort();
        state.searchRequest = null;
        cancelFold(state);
        state.search = state.fold = state.previousFold = null;
        results.hidden = true;
        expand.disabled = true;
        if (dialog.hasAttribute("data-expanded")) setExpanded(false);
        compute.disabled = false;
    }

    function searchEdited() {
        searchInput.calibration_percent.disabled = searchInput.calibration.disabled || !searchInput.calibration.checked;
        if (!active?.endpoint || (!active.search && !active.searchRequest)) return;
        clearSearch(active);
        status.textContent = "Search settings changed. Choose Compute to update the results.";
    }
    on(searchForm, "input", searchEdited);
    on(searchForm, "change", searchEdited);

    on(searchForm, "submit", async event => {
        event.preventDefault();
        const state = active;
        if (!state?.endpoint || compute.disabled) return;
        clearSearch(state);
        const options = searchOptions();
        if (!options) {
            status.textContent = "Enter positive periods in increasing order and positive samples per peak.";
            return;
        }
        const controller = state.searchRequest = new AbortController();
        const requestSignal = AbortSignal.any([state.controller.signal, controller.signal]);
        compute.disabled = true;
        status.textContent = "Computing periodogram and spectral window…";
        try {
            const search = await scienceArrays.read(`${state.endpoint}/search`, {...state.expected, kind: "periodicity-search"},
                requestSignal, post(options));
            if (requestSignal.aborted) return;
            if (!matches(options, searchOptions()) || !currentSearch(state, search)) {
                throw new Error("The result does not match the current search. Choose Compute again.");
            }
            state.search = search;
            showSearch(state);
            status.textContent = `${search.frequency.length} trials · ${search.settings.weighted ? "Weighted" : "Unweighted"} · ` +
                (search.fap.some(Number.isFinite) ? "Approximate Baluev FAP" : "FAP unavailable");
            await refold();
        } catch (error) {
            if (!requestSignal.aborted) status.textContent = error.message;
        } finally {
            if (!requestSignal.aborted) {
                state.searchRequest = null;
                compute.disabled = false;
            }
        }
    });

    function drawFold(state) {
        const {search, fold, source} = state;
        const normalized = Boolean(fold.cycle_summary);
        const order = Array.from(fold.phase.keys())
            .filter(i => !normalized || Number.isFinite(fold.normalized_value[i]))
            .sort((a, b) => fold.phase[a] - fold.phase[b]);
        const x = order.map(i => fold.phase[i]);
        const y = order.map(i => normalized ? fold.normalized_value[i] : source.amplitude[search.used_index[i]]);
        const error = order.map(i => normalized ? fold.normalized_effective_uncertainty[i] : search.effective_uncertainty[i]);
        const integral = source.source_type === "velocity_integral";
        const unit = search.provenance.amplitude_unit;
        const diagnostic = scienceArrays.profileLabels[source.source_type];
        const title = normalized ? "Normalized value [0–1]" : diagnostic ? `${diagnostic} (km/s)` : integral
            ? `Integrated flux density (${unit ?? (search.provenance.spectral_amplitude_unit.status || "undeclared") + " units × km/s"})`
            : unit ? `Amplitude (${unit})` : "Amplitude";
        const repeat = twoCycles.checked;
        function sampleDetails(index) {
            const i = order[index % order.length], j = search.used_index[i];
            const time = `Time: ${source.mjd[j]} MJD UTC`;
            if (!normalized) return time;
            const physical = unit ?? (integral ? "undeclared units × km/s" : "undeclared units");
            return [time, `Observation ${source.observation_ids[j]} · Cycle ${fold.cycle_index[i]} (${fold.cycle_count[i]} accepted)`,
                `${source.source_type} · ${source.amplitude[j]} ${physical}`,
                `Min ${fold.cycle_min[i]} · Max ${fold.cycle_max[i]}`,
                `Stored error ${format(source.rms[j])} · Effective ${format(search.effective_uncertainty[i])}`,
                `Normalized stored error ${format(fold.normalized_stored_uncertainty[i])}`].join("\n");
        }
        state.charts.fold.setData([{
            name: state.name, detail: source.label, color: "#bf497a", points: true, connected: false,
            // A phase just below one can round to two after the addition.
            x: repeat ? x.concat(x.map(phase => Math.min(1 + phase, 2 - Number.EPSILON))) : x,
            y: repeat ? y.concat(y) : y,
            error: diagnostic ? null : repeat ? error.concat(error) : error,
            xLabel: "Phase (cycles)",
            valueLabel: normalized || integral || diagnostic ? title : null,
            errorLabel: normalized ? "Normalized effective uncertainty" : integral ? (search.settings.calibration ? "Propagated uncertainty with calibration" : "Propagated uncertainty")
                : search.settings.calibration ? "RMS with calibration uncertainty" : "Stored RMS",
            sampleDetails,
        }], {x: {title: "Phase (cycles)"}, y: {title}},
        false, {range: [0, repeat ? 2 : 1]});
    }

    function setPeriod(period) {
        foldInput.period_days.value = period;
        refold();
    }

    function setOffset(value) {
        foldInput.phase_offset.value = offsetSlider.value = value;
    }

    function foldOptions(state) {
        // Read decimal strings to retain the full precision of typed and grid periods.
        const period = Number(foldInput.period_days.value);
        const anchor = Number(foldInput.phase_anchor_mjd.value);
        const offset = Number(foldInput.phase_offset.value);
        if (!foldForm.checkValidity() || !(period > 0) || !Number.isFinite(anchor + offset * period)) return null;
        return {search_id: state.search.search_id, period_days: period, phase_anchor_mjd: anchor,
            phase_offset: offset, normalize_each_cycle: normalize.checked};
    }

    function matchesFold(options, fold) {
        return fold && matches(options, {...fold, normalize_each_cycle: Boolean(fold.cycle_summary)}) &&
            fold.phase_reference_mjd === options.phase_anchor_mjd + options.phase_offset * options.period_days;
    }

    function cancelFold(state) {
        clearTimeout(state.foldTimer);
        state.foldRequest?.controller.abort();
        state.foldRequest = null;
        exportButton.disabled = true;
        get("fold").style.visibility = "hidden";
    }

    async function refold(delay = 0) {
        const state = active;
        if (!state?.search) return;
        const options = foldOptions(state);
        if (options) offsetSlider.value = options.phase_offset;
        if (matchesFold(options, state.fold) || matches(options, state.foldRequest?.options)) return;
        cancelFold(state);
        // Keep the last successful arrays only as a cache for offset-only refolds.
        if (state.fold) state.previousFold = state.fold;
        state.fold = null;
        const period = Number(foldInput.period_days.value);
        state.period = period > 0 ? period : undefined;
        const peak = state.search.peaks.findIndex(peak => peak.period === period);
        peakSelect.value = peak < 0 ? "" : String(peak);
        for (const key of ["gls", "window"]) state.charts[key].frame.schedule(false);
        if (!options) {
            foldStatus.textContent = "Enter a positive period, a finite UTC MJD and an offset from 0 to 1.";
            return;
        }
        foldStatus.textContent = "Folding…";
        if (delay) {
            state.foldTimer = setTimeout(() => refold(), delay);
            return;
        }
        const controller = new AbortController();
        state.foldRequest = {controller, options};
        const requestSignal = AbortSignal.any([state.controller.signal, controller.signal]);
        const previous = state.previousFold;
        const reuse = options.normalize_each_cycle && previous?.cycle_summary &&
            previous.period_days === period && previous.phase_anchor_mjd === options.phase_anchor_mjd;
        const request = {...options, normalize_each_cycle: options.normalize_each_cycle && !reuse};
        const expected = {...state.expected, kind: "periodicity-fold", searchId: options.search_id,
            usedCount: state.search.used_index.length, normalize: request.normalize_each_cycle, foldOptions: request};
        try {
            const response = await scienceArrays.read(`${state.endpoint}/fold`, expected, requestSignal, post(request));
            if (requestSignal.aborted) return;
            if (!currentSearch(state, state.search)) return searchEdited();
            const fold = reuse ? {...previous, ...response} : response;
            if (!matches(options, foldOptions(state)) || !matchesFold(options, fold)) {
                throw new Error("The result does not match the current parameters. Choose Fold again.");
            }
            const changed = Boolean(previous?.cycle_summary) !== options.normalize_each_cycle;
            state.fold = fold;
            state.previousFold = null;
            drawFold(state);
            if (changed) state.charts.fold.frame.setRange({y: null});
            foldStatus.textContent = `${fold.period_days} days · Phase zero at UTC MJD ${fold.phase_reference_mjd}`;
            const summary = fold.cycle_summary;
            if (summary) {
                const {represented, normalized, singleton, constant, observations} = summary;
                if (!normalized) foldStatus.textContent += " · No cycle has two distinct measurements.";
                foldStatus.textContent += ` · ${represented} cycles · ${normalized} normalized · ${singleton + constant} unavailable` +
                    ` (${singleton} singleton, ${constant} constant) · ${observations} observations normalized · ` +
                    `${fold.phase.length - observations} unavailable. Incomplete sampling may distort the profile.`;
            }
            get("fold").style.visibility = "";
            expand.disabled = exportButton.disabled = false;
        } catch (error) {
            if (!requestSignal.aborted) {
                state.fold = null;
                foldStatus.textContent = error.message;
            }
        } finally {
            if (!requestSignal.aborted) state.foldRequest = null;
        }
    }

    on(get("rows"), "toggle", () => { if (get("rows").open && active?.search) excludedRows(); });
    on(weightedWindow, "change", () => drawWindow(active));
    on(foldForm, "submit", event => { event.preventDefault(); refold(); });
    on(peakSelect, "change", () => {
        if (peakSelect.value !== "") setPeriod(active.search.peaks[Number(peakSelect.value)].period);
    });
    function editFold({target, type}) {
        if (!active?.search) return;
        if (target === foldInput.phase_anchor_mjd && target.value !== active.anchor) {
            active.phaseAnchorEdited = true;
            active.anchor = target.value;
            if (target.validity.valid) setOffset(0);
        }
        if (target === offsetSlider) setOffset(target.value);
        refold(type === "input" ? (target === offsetSlider ? 80 : 200) : 0);
    }
    for (const field of [foldInput.period_days, foldInput.phase_anchor_mjd, foldInput.phase_offset, offsetSlider]) {
        on(field, "input", editFold);
        on(field, "change", editFold);
        on(field, "blur", editFold);
    }
    on(normalize, "input", () => refold());
    on(normalize, "change", () => refold());

    on(twoCycles, "change", () => {
        if (!active.fold) return;
        drawFold(active);
        active.charts.fold.frame.setRange({x: null});
    });
    on(dialog, "close", () => { if (!dialog.open) close(); });
    on(document.getElementById("close-periodicity"), "click", () => dialog.close());
    signal.addEventListener("abort", close, {once: true});
    on(exportButton, "click", () => {
        const state = active;
        if (!dialog.open || !state?.search) return;
        if (!currentSearch(state, state.search)) return searchEdited();
        if (!matchesFold(foldOptions(state), state.fold)) return refold();
        if (state.weightedWindow !== weightedWindow.checked) drawWindow(state);
        downloadPeriodicity(state, state.weightedWindow);
    });
    return {open, invalidate};
}
