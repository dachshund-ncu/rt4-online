"use strict";

const byId = (id) => document.getElementById(id);
const datasetUrl = byId("viewer").dataset.datasetUrl;
if (datasetUrl) startViewer(datasetUrl);

window.addEventListener("pageshow", event => {
    if (event.persisted) location.reload();
});

async function startViewer(url, previous = null) {
    const lifetime = new AbortController();
    const {signal} = lifetime;
    const on = (target, type, listener, options) => target.addEventListener(type, listener, {...options, signal});
    const traceColors = () => document.documentElement.dataset.theme === "light"
        ? {I: "#167846", V: "#833b9c", LHC: "#b22636", RHC: "#235ba4"}
        : {I: "#50d187", V: "#d8a2fb", LHC: "#ff727c", RHC: "#76aaff"};
    const plots = {
        dynamic: {node: byId("dynamic-spectrum-chart"), status: byId("dynamic-status")},
        spectrum: {node: byId("spectrum-chart"), status: byId("spectrum-status")},
        light: {node: byId("light-curve-chart"), status: byId("light-status")},
    };
    const workspaces = Object.fromEntries(["spectrum", "light"].map(key => [key, {
        node: byId(`${key}-workspace-chart`), tools: byId(`${key}-workspace-tools`),
        curves: [], hidden: new Set(), marked: new Set(), selectedTrace: null, requests: new Set(), generation: 0, dirty: true,
    }]));
    const diagnostics = {
        rms: {node: byId("diagnostic-rms-chart")},
        tsys: {node: byId("diagnostic-tsys-chart")},
        integrated: {node: byId("diagnostic-integrated-chart")},
    };
    const model = byId("integral-model");
    model.value = "auto";
    const diagnosticPol = byId("diagnostic-polarization");
    const connectDiagnostics = byId("connect-diagnostics");
    const diagnosticsStatus = byId("diagnostics-status");
    let diagnosticRange;
    const state = {
        dataset: null, observations: new Map(), id: null, polarization: byId("polarization").value, velocity: previous?.velocity ?? null,
        channel: null, epochRange: null, velocityRange: null,
        selectionBounds: null,
    };
    const panels = byId("view-panels");
    const tabs = [...document.querySelectorAll("[data-view][role=tab]")];
    const reset = byId("reset-zoom");
    const readout = byId("channel-readout");
    const menu = byId("dynamic-menu");
    const actionStatus = byId("workspace-action");
    const sourceFits = byId("back-source-fits");
    if (sourceFits && window.frameElement?.sourceFits) {
        sourceFits.hidden = false;
        on(sourceFits, "click", async () => {
            if (!state.id || sourceFits.disabled) return;
            const {id, dataset: {revision}} = state;
            sourceFits.disabled = true;
            actionStatus.textContent = "Checking original SSDDR product…";
            try {
                await window.frameElement.sourceFits(id, revision,
                    () => !signal.aborted && state.id === id && state.dataset.revision === revision);
                actionStatus.textContent = "";
            } catch (error) {
                actionStatus.textContent = error.message + " Verify the original FITS in SSDDR.";
            } finally {
                sourceFits.disabled = false;
            }
        });
    }
    const workspacePanel = byId("workspace");
    const rangeMenu = byId("range-menu");
    const rangeSummary = rangeMenu.querySelector("summary");
    const logColors = byId("log-colors");
    const colorPalette = byId("color-palette");
    const connectPreview = byId("connect-preview");
    const maskGaps = byId("mask-gaps");
    const observationChooser = byId("observation-chooser");
    const observationOptions = byId("observation-options");
    const chooseObservation = byId("open-observations");
    const openProperties = byId("open-properties");
    const traceManager = byId("trace-manager");
    const traceList = byId("trace-manager-list");
    const removeSelected = byId("remove-selected");
    const noVisibleSamples = "No visible samples to fit.";
    const analyzePeriodicity = byId("analyze-periodicity");
    const analyzePeriodicityControl = byId("analyze-periodicity-control");
    const periodicity = bindPeriodicity(signal, () => workspaces.light.selectedTrace);
    const lightGroup = byId("light-group");
    const lightCameras = new Map();
    const openVelocityAverage = byId("open-velocity-average");
    let menuSelection = null;
    let nextCurveId = 0;
    const {profileLabels} = scienceArrays;
    const isProfile = operation => Object.hasOwn(profileLabels, operation);
    let nativeMap;
    const rotation = bindRotation(state, on, signal, applyRotation);
    let colorTimer;
    const allPlots = [...Object.values(plots), ...Object.values(workspaces), ...Object.values(diagnostics)];

    function disposeViewer() {
        lifetime.abort();
        clearTimeout(colorTimer);
        for (const plot of allPlots) {
            plot.request?.abort();
            for (const request of plot.requests ?? []) request.abort();
            plot.requests?.clear();
            plot.chart?.dispose();
            plot.node.scientificPlot = plot.chart = plot.data = null;
            if (plot.curves) plot.curves.length = 0;
        }
        nativeMap = null;
        byId("collect-diagnostics").disabled = true;
        state.observations.clear();
        state.observationIds = null;
        state.dataset = null;
    }
    on(window, "pagehide", disposeViewer, {once: true});
    on(document, "flag-revision", event => {
        const saved = {
            ids: state.observationIds ?? [], id: state.id, velocity: state.velocity,
            range: plots.dynamic.chart?.frame.range,
            mode: plots.dynamic.chart?.frame.mode,
            previews: {light: plots.light.chart?.frame.manual, spectrum: plots.spectrum.chart?.frame.manual},
        };
        disposeViewer();
        // A membership change invalidates every result and every revision-bound request.
        setPlotControls("dynamic", false);
        for (const control of document.querySelectorAll("[data-export], #open-properties, #open-observations, #open-velocity-average")) {
            control.disabled = true;
        }
        for (const id of ["diagnostic-epochs", "diagnostics-status", "tsys-status", "active-filename-badge",
            "header-table-container", "scientific-range", "channel-readout", "observation-readout", "trace-manager-list"]) {
            byId(id).replaceChildren();
        }
        byId("integration-sampling").hidden = true;
        byId("integration-range").textContent = "Use an integration action in Dynamic Spectrum.";
        observationOptions.replaceChildren();
        actionStatus.textContent = "Session flags updated. Collected curves and analysis were cleared.";
        startViewer(event.detail.dataset_url, saved);
    });

    function selectView(button) {
        const view = button.dataset.view;
        if (traceManager.matches(":popover-open")) traceManager.hidePopover();
        for (const tab of tabs) {
            tab.setAttribute("aria-selected", String(tab === button));
            tab.tabIndex = tab === button ? 0 : -1;
        }
        for (const options of panels.querySelectorAll(".tool-options:popover-open")) options.hidePopover();
        panels.dataset.view = view;
        panels.setAttribute("aria-labelledby", button.id);
        panels.querySelectorAll("[data-panel]").forEach(panel =>
            panel.toggleAttribute("data-active", panel.dataset.panel === view));
        byId("polarization").parentElement.hidden = view !== "dynamic";
        byId("open-observations").hidden = byId("open-properties").hidden = Boolean(workspaces[view]);
        byId("active-filename-badge").hidden = Boolean(workspaces[view]);
        byId("observation-readout").hidden = byId("channel-readout").hidden = Boolean(workspaces[view]);
        byId("reset-zoom-label").textContent = workspaces[view] ? "Set default range" : "Reset Zoom";
        reset.title = workspaces[view] ? "Fit visible traces" :
            view === "dynamic" ? "Fit the complete dynamic spectrum without changing analysis bounds" : "Fit the plots in this view";
        if (actionStatus.textContent === noVisibleSamples) actionStatus.textContent = "";
        closeMenu();
        rangeMenu.open = false;
        if (workspaces[view]) renderWorkspace(view);
        if (view === "diagnostics" && state.dataset) loadDiagnostics();
    }

    tabs.forEach(tab => on(tab, "click", () => selectView(tab)));

    on(chooseObservation, "click", () => {
        observationOptions.value = state.id;
        observationChooser.showModal();
    });
    on(byId("cancel-observations"), "click", () => observationChooser.close());
    const observationForm = observationOptions.form;
    on(observationForm, "submit", event => {
        event.preventDefault();
        selectObservation(observationOptions.value);
        observationChooser.close();
    });
    on(observationOptions, "dblclick", () => observationForm.requestSubmit());
    on(openProperties, "click", () => byId("observation-properties").showModal());

    function showWelcome(show) {
        if (traceManager.matches(":popover-open")) traceManager.hidePopover();
        workspacePanel.hidden = show;
        byId("workspace-status").hidden = show;
        byId("back-to-welcome").hidden = show;
        byId("welcome").hidden = !show;
        closeMenu();
        rangeMenu.open = false;
        (show ? byId("resume-workspace") : tabs.find(tab => tab.tabIndex === 0)).focus();
    }

    on(byId("back-to-welcome"), "click", () => showWelcome(true));
    on(byId("resume-workspace"), "click", () => showWelcome(false));
    registerViewerShortcuts({
        move: moveSelection,
        dynamicActive: () => !workspacePanel.hidden && panels.dataset.view === "dynamic" &&
            plots.dynamic.ready && !plots.dynamic.node.hidden,
        blocked: () => !menu.hidden || rangeMenu.open || document.querySelector(":popover-open"),
        cancelZoom: () => !workspacePanel.hidden && (figure.cancelZoom() || allPlots.some(({node, chart}) =>
            node.getClientRects().length && chart?.frame.cancelZoom())),
    }, signal);

    on(reset, "click", () => {
        if (panels.dataset.view === "diagnostics") {
            for (const plot of Object.values(diagnostics)) plot.chart?.frame.reset();
            return;
        }
        const workspace = workspaces[panels.dataset.view];
        if (workspace === workspaces.light && figure.multi()) return figure.reset();
        for (const plot of workspace ? [workspace] : Object.values(plots)) plot.chart?.frame.reset();
    });

    const curveTime = id => bindCurveTime(byId(id), () => state.times, () => plots.dynamic.chart, signal);
    const intervalTime = curveTime("velocity-average-form");
    const sampleTime = curveTime("sample-form");
    const exportTime = curveTime("export-form");

    bindDownloads(key => {
        if (!state.dataset) return null;
        if (key === "velocity-average") {
            const bounds = readIntervalBounds();
            const span = intervalTime.read();
            if (!bounds || !span) return;
            const {endpoint} = selectedEpochRange(...span);
            const form = new FormData(intervalForm);
            const values = integralOptions.disabled ? [{...bounds, observation_range: endpoint}]
                : form.getAll("quantity").map(source_type => ({source_type, ...bounds, ...endpoint,
                    ...(isProfile(source_type) ? {polarization: form.get("polarization")} : {})}));
            if (!values.length) {
                intervalStatus.textContent = "Choose at least one quantity.";
                return;
            }
            return {url: state.dataset.export_urls["physical-light"], integrationModel: model.value, timeSeries: true, values};
        }
        const epochs = data => ({first: data.observation_ids[0], last: data.observation_ids.at(-1)});
        const values = {
            "spectrum-preview": () => [state.id],
            "light-preview": () => [{velocity: plots.light.data.requested_velocity}],
            spectrum: () => workspaces.spectrum.curves.map(({data}) => data.observation?.id ?? epochs(data)),
            light: () => workspaces.light.curves.map(({data, operation, polarization}) => ({
                source_type: operation,
                ...(operation === "velocity_integral" || isProfile(operation) ? epochs(data) : {observation_range: epochs(data)}),
                ...(isProfile(operation) ? {polarization} : {}),
                ...(operation === "single_velocity" ? {velocity: data.requested_velocity}
                    : {velocity_min: data.velocity_bounds[0], velocity_max: data.velocity_bounds[1]}),
            })),
            rms: () => [epochs(diagnostics.rms.data)],
            tsys: () => [epochs(diagnostics.tsys.data)],
            diagnostics: () => [epochs(diagnostics.rms.data)],
            integrated: () => {
                const data = diagnostics.integrated.data;
                if (!data.channel_bounds) {
                    const [velocity_min, velocity_max] = data.velocity_bounds;
                    return [{...epochs(data), velocity_min, velocity_max}];
                }
                const [lower, upper] = data.channel_bounds;
                return [{...epochs(data), lower, upper}];
            },
        }[key]();
        let kind = key;
        if (key === "light-preview" || key === "light") kind = "physical-light";
        if (key === "integrated" && !diagnostics.integrated.data.channel_bounds) kind = "physical-integrated";
        const selection = {url: state.dataset.export_urls[kind], integrationModel: model.value,
            timeSeries: !kind.startsWith("spectrum"), values};
        if (key === "light") selection.labels = workspaces.light.curves.map(curve => numberedCurve(curve.uid, curve.name));
        if (key === "light-preview" || key === "integrated") selection.resolve = span => {
            const {endpoint} = selectedEpochRange(...span);
            return [{...values[0], ...(key === "light-preview" ? {observation_range: endpoint} : endpoint)}];
        };
        return selection;
    }, exportTime, signal);

    function failureText(error) {
        if (error instanceof RangeError) return "The browser could not allocate or render this result. Free browser memory and reload the workspace.";
        return error.message || "The viewer could not render this result.";
    }

    async function readJSON(endpoint, signal) {
        const response = await fetch(endpoint, {signal});
        let data;
        try {
            data = await response.json();
        } catch (error) {
            if (signal?.aborted || error instanceof RangeError) throw error;
            throw new Error(response.ok ? "The browser could not read the scientific response. Reload the workspace to retry."
                : `The viewer request failed (HTTP ${response.status}). Try again.`);
        }
        if (!response.ok) throw new Error(data.error?.message || "The viewer request failed.");
        return data;
    }

    function failPlot(key, error) {
        const plot = plots[key];
        plot.node.hidden = true;
        plot.status.dataset.error = "";
        plot.status.textContent = failureText(error);
        setPlotControls(key, false);
        if (key === "light") {
            readout.textContent = "Light curve unavailable";
        }
        if (key === "dynamic") {
            clearTimeout(colorTimer);
            byId("rotate-toggle").disabled = true;
        }
        plot.chart?.dispose();
        plot.chart = plot.node.scientificPlot = null;
        plot.ready = false;
        plot.data = null;
    }

    function failWorkspace(workspace, error) {
        workspace.chart?.dispose();
        workspace.chart = workspace.node.scientificPlot = null;
        workspace.node.hidden = true;
        workspace.ready = false;
        workspace.dirty = true;
        actionStatus.textContent = failureText(error);
    }

    function amplitudeLabel(data) {
        const {unit, status} = data.amplitude_unit;
        if (unit) return `Amplitude (${unit})`;
        return status ? `Amplitude (${status} units)` : "Amplitude (unit undeclared)";
    }

    function activeIndex() {
        return state.observations.get(state.id).ordinal - 1;
    }

    function selectionMarker(key, data) {
        const channel = state.channel;
        if (key === "spectrum" && data.observation.id === state.id && channel !== null) {
            return {x: data.velocity[channel], y: data.samples.at(state.polarization, 0, channel)};
        }
        if (key === "light" && data.requested_velocity === state.velocity) {
            const index = activeIndex();
            const value = data.samples.at(state.polarization, index);
            if (Number.isFinite(value)) return {x: data.mjd[index], y: value};
        }
        return null;
    }

    function updateMarkers() {
        const map = plots.dynamic.node;
        if (plots.dynamic.ready && !map.hidden) {
            const column = state.observations.get(state.id).ordinal - 1;
            plots.dynamic.chart.setSelection(column, state.channel);
        }
        for (const key of ["spectrum", "light"]) {
            const plot = plots[key];
            if (!plot.ready || plot.node.hidden || !plot.data) continue;
            plot.chart.setMarker(selectionMarker(key, plot.data));
        }
        updateDiagnosticMarkers();
    }

    on(document, "viewer-theme", () => {
        for (const key of ["spectrum", "light"]) {
            const trace = plots[key].chart?.traces[0];
            if (trace) trace.color = traceColors()[state.polarization];
        }
        for (const plot of allPlots) plot.chart?.frame.schedule();
    });

    function nativeCurve(velocity) {
        const {rows} = plots.dynamic.chart;
        const column = () => new Float64Array(rows.length).fill(NaN);
        const native_channel = column(), native_velocity = column();
        const amplitude = {LHC: column(), RHC: column()};
        const noisePols = Object.keys(nativeMap.rms);
        const independent = new Set(state.dataset.rotation.independent);
        const points = {};
        const rms = Object.fromEntries(noisePols.map(pol => [pol, column()]));
        rows.forEach(({edges, centers}, i) => {
            const channel = plotGeometry.bin(edges, velocity);
            if (channel < 0) return;
            native_channel[i] = channel + 1;
            native_velocity[i] = centers[channel];
            for (const pol of ["LHC", "RHC"]) amplitude[pol][i] = nativeMap.samples.at(pol, i, channel);
            if (independent.has(i)) points[i] = ["I", "V"].map(pol => nativeMap.samples.at(pol, i, channel));
            for (const pol of noisePols) rms[pol][i] = nativeMap.rms[pol][i];
        });
        const {dataset_id, revision, observation_ids, mjd, warnings, amplitude_unit, channel_noise} = nativeMap;
        return {dataset_id, revision, observation_ids, mjd, warnings, amplitude_unit, ...channel_noise,
            requested_velocity: velocity, native_channel, native_velocity, rms,
            samples: scienceArrays.circularSamples(amplitude, nativeMap.stokes_bytes, null, {}, points)};
    }

    function readArrays(kind, endpoint, identifier, requestSignal) {
        if (kind === "light" && nativeMap && plots.dynamic.ready) return nativeCurve(identifier);
        const target = new URL(endpoint, location.href);
        target.searchParams.set("transport", "circular");
        return scienceArrays.read(target, {
            circular: true,
            kind: kind === "light" ? "physical-light" : kind,
            datasetId: state.dataset.dataset_id, revision: state.dataset.revision,
            observationIds: state.observationIds,
            ...(kind === "spectrum" ? {observationId: identifier} : {velocity: identifier}),
        }, requestSignal ? AbortSignal.any([signal, requestSignal]) : signal);
    }

    async function refresh(key, endpoint, identifier, apply) {
        const plot = plots[key];
        plot.request?.abort();
        const controller = new AbortController();
        plot.request = controller;
        plot.status.textContent = "Loading…";
        setPlotControls(key, false);
        delete plot.status.dataset.error;
        try {
            const data = await readArrays(key, endpoint, identifier, controller.signal);
            if (signal.aborted || controller.signal.aborted) return;
            apply(data);
            plot.data = data;
            plot.chart ??= new LinePlot(plot.node, {
                click: index => {
                    if (key === "light") selectObservation(plot.data.observation_ids[index]);
                    else if (plot.data.observation.id === state.id) selectChannel(index, plot.data.velocity);
                },
                error: error => failPlot(key, error),
            });
            plot.node.scientificPlot = plot.chart;
            plot.node.hidden = false;
            drawPreview(key);
            if (!plot.ready && previous?.previews[key]) plot.chart.frame.setRange(previous.previews[key]);
            plot.chart.frame.draw();
            plot.ready = true;
            reset.disabled = false;
            plot.status.textContent = data.warnings.join(" ");
            setPlotControls(key, true);
            updateMarkers();
        } catch (error) {
            if (signal.aborted || controller.signal.aborted) return;
            failPlot(key, error);
        }
    }

    function setPlotControls(key, enabled) {
        if (key === "dynamic") {
            for (const control of [logColors, colorPalette, maskGaps, byId("native-export"), byId("average-epochs"), byId("integrate-interval"),
                byId("integrate-velocity"), byId("open-velocity-integral"),
                ...rangeMenu.querySelectorAll("button")]) {
                control.disabled = !enabled;
            }
        } else {
            document.querySelector(`[data-export="${key}-preview"]`).disabled = !enabled;
            if (key === "light") connectPreview.disabled = !enabled;
        }
    }

    function previewName(key, data, digits = 3) {
        if (key === "light") {
            const channel = data.native_channel[0];
            const label = Number.isFinite(channel) && data.native_channel.every(value => value === channel)
                ? `Channel ${channel}` : "Radio velocity";
            return `${label} · ${data.requested_velocity.toFixed(digits)} km/s`;
        }
        const ordinal = state.observations.get(data.observation.id).ordinal;
        return `[${ordinal - 1}] ${data.observation.utc} · ${state.polarization}`;
    }

    function integralUnit(data) {
        return data.integrated_unit ?? `${data.amplitude_unit.status || "undeclared"} units × km/s`;
    }

    function applyIntegralModel(data) {
        if (!data?.hanning) return;
        data.integration_model = model.value;
        const choices = data.model_choices[model.value];
        const summary = new Set();
        for (const [i, provenance] of data.smoothing.entries()) {
            const {effective, reason} = choices[provenance];
            const corrected = effective === "hanning_single_pass_trapezoid_v1";
            summary.add(`${corrected ? "Hanning" : "Independent"} · ${reason.replaceAll("_", " ")}`);
            const values = corrected ? data.hanning : data.independent;
            for (const pol of Object.keys(data.rms)) data.rms[pol][i] = values[pol][i];
        }
        data.errorSummary = [...summary].join(" / ");
    }

    function integralDetail(data, pol, i) {
        const {effective, reason} = data.model_choices[data.integration_model][data.smoothing[i]];
        const sigma = data.rms[pol][i];
        const snr = sigma > 0 ? scienceArrays.values(data, pol)[i] / sigma : NaN;
        return ` · ${effective} · ${reason.replaceAll("_", " ")}` +
            (Number.isFinite(snr) ? ` · S/N ${snr.toFixed(2)}` : "");
    }

    const clearIntervals = bindProfileIntervals(workspaces.light, signal, model, () => {
        workspaces.light.dirty = true;
        renderWorkspace("light", {preserveRange: true});
    });
    on(model, "change", () => {
        const hadIntervals = workspaces.light.curves.some(c => c.interval);
        clearIntervals();
        const integrated = diagnostics.integrated.data;
        const affected = workspaces.light.curves.filter(curve => curve.operation === "velocity_integral");
        periodicity.invalidate(new Set(affected.map(curve => curve.uid)));
        for (const data of new Set([integrated, ...affected.map(curve => curve.data)])) applyIntegralModel(data);
        if (integrated) drawDiagnostics();
        if (affected.length || hadIntervals) {
            workspaces.light.dirty = true;
            renderWorkspace("light", {preserveRange: true});
        }
    });

    function canvasTrace(data, polarization, scatter, color, connected, operation) {
        const integral = operation === "velocity_integral";
        const averaged = operation === "velocity_average";
        let sampleDetails = null;
        if (averaged || integral || isProfile(operation)) {
            sampleDetails = index => {
                const count = data.channel_count[index];
                const from = data.velocity_start[index].toFixed(6);
                const to = data.velocity_end[index].toFixed(6);
                return `${count} native channel${count === 1 ? "" : "s"} · ${from} to ${to} km/s` + (integral ? integralDetail(data, polarization, index) : "");
            };
        } else if (scatter) {
            sampleDetails = index => `Native channel ${data.native_channel[index]} · ${data.native_velocity[index].toFixed(6)} km/s`;
        }
        return {
            x: scatter ? data.mjd : data.velocity,
            y: scienceArrays.values(data, polarization, operation),
            error: scatter && !isProfile(operation) ? data.rms[polarization] : null,
            mjd: scatter ? data.mjd : null,
            sampleDetails,
            valueLabel: isProfile(operation) ? `${profileLabels[operation]} (km/s)` : integral ? `Integrated flux density (${integralUnit(data)})` : averaged ? "Mean amplitude" : null,
            errorLabel: integral ? `Propagated uncertainty (${integralUnit(data)})` : null,
            points: scatter,
            connected: !scatter || connected,
            color,
        };
    }

    const canvasVelocity = {title: "Radio velocity (km/s)"};
    const canvasTime = {title: "Time (MJD UTC)", decimals: 4};
    const canvasCalendarTime = {...canvasTime, top: {title: "Year", ticks: plotGeometry.yearTicks}};

    function diagnosticTrace(data, values, name, color, valueLabel, connected) {
        return {id: name, name, x: data.mjd, y: values, mjd: data.mjd, points: true, connected, color, valueLabel};
    }

    function updateDiagnosticMarkers() {
        for (const plot of Object.values(diagnostics)) {
            if (!plot.chart || !plot.data) continue;
            const index = state.observations.get(state.id).ordinal - plot.data.epoch_range.first_epoch;
            const trace = plot.chart.traces[0];
            plot.chart.setMarker(index < 0 || index >= plot.data.observation_ids.length || !trace
                ? null : {x: trace.x[index], y: trace.y[index]});
        }
    }

    function drawDiagnostic(plot, trace, label) {
        plot.chart ??= new LinePlot(plot.node, {
            click: index => selectObservation(plot.data.observation_ids[index]),
            error: error => { diagnosticsStatus.textContent = failureText(error); },
        });
        plot.node.scientificPlot = plot.chart;
        const x = plot === diagnostics.integrated ? canvasCalendarTime : canvasTime;
        plot.chart.setData([trace], {x, y: {title: label}}, true);
    }

    function noiseLabel(data) {
        if (data.noise_estimator === "mad3x5_pooled_within_region_std_v1") return "3σ clipped noise";
        if (data.noise_estimator === "pooled_within_region_std_v1") return "Pooled noise";
        return "Legacy RMS";
    }

    function drawDiagnostics() {
        const pol = diagnosticPol.value;
        const colors = traceColors();
        const data = diagnostics.rms.data;
        const connect = connectDiagnostics.checked;
        if (data) {
            const rmsUnit = amplitudeLabel(data).replace("Amplitude", "RMS");
            const temperature = diagnosticTrace(data, data.tsys, "Tsys", colors.I, "Tsys (K)", connect);
            const rms = diagnosticTrace(data, data.rms[pol], `${noiseLabel(data)} · ${pol}`, colors[pol], rmsUnit, connect && !data.mixed_units);
            drawDiagnostic(diagnostics.rms, rms, rmsUnit);
            drawDiagnostic(diagnostics.tsys, temperature, "Tsys (K)");
        }
        const integrated = diagnostics.integrated.data;
        if (integrated) {
            const unit = integralUnit(integrated);
            const label = `Integrated intensity (${unit})`;
            const trace = diagnosticTrace(integrated, scienceArrays.values(integrated, pol), `Integrated · ${pol}`, colors[pol], label, connect);
            const status = byId("integration-range");
            status.textContent = status.textContent.split(" • ")[0] + " • " + integrated.errorSummary;
            trace.sampleDetails = index => integralDetail(integrated, pol, index);
            if (integrated.channel_count) trace.sampleDetails = index =>
                `${integrated.channel_count[index]} native channels · ${integrated.velocity_start[index].toFixed(6)} to ${integrated.velocity_end[index].toFixed(6)} km/s` + integralDetail(integrated, pol, index);
            drawDiagnostic(diagnostics.integrated, {...trace, error: integrated.rms[pol], errorLabel: "Integrated uncertainty"}, label);
        }
        updateDiagnosticMarkers();
    }

    async function loadDiagnostics() {
        const {endpoint, ...epochs} = selectedEpochRange();
        const range = `${endpoint.first}:${endpoint.last}`;
        if (diagnosticRange === range) return;
        diagnosticRange = range;
        diagnostics.rms.request?.abort();
        const controller = diagnostics.rms.request = new AbortController();
        const requestSignal = AbortSignal.any([signal, controller.signal]);
        const target = new URL(state.dataset.diagnostics_url, location.href);
        target.search = new URLSearchParams(endpoint);
        diagnosticsStatus.textContent = "Loading observation diagnostics…";
        try {
            const data = await scienceArrays.read(target, {
                kind: "diagnostics", datasetId: state.dataset.dataset_id, revision: state.dataset.revision, ...epochs,
            }, requestSignal);
            if (requestSignal.aborted) return;
            diagnostics.rms.data = diagnostics.tsys.data = data;
            for (const kind of ["rms", "tsys", "diagnostics"]) {
                document.querySelector(`[data-export="${kind}"]`).disabled = false;
            }
            byId("diagnostic-epochs").textContent = `Epochs ${epochs.firstEpoch}–${epochs.lastEpoch}`;
            const missing = data.tsys.reduce((count, sample) => count + Number(!Number.isFinite(sample)), 0);
            byId("tsys-status").textContent = missing ? `Tsys unavailable for ${missing} of ${data.tsys.length} observations.` : "";
            diagnosticsStatus.textContent = data.warnings.join(" ");
            drawDiagnostics();
            reset.disabled = false;
        } catch (error) {
            if (!requestSignal.aborted) {
                diagnosticRange = null;
                diagnosticsStatus.textContent = failureText(error);
            }
        }
    }

    on(diagnosticPol, "change", drawDiagnostics);
    on(connectDiagnostics, "change", drawDiagnostics);
    on(document, "viewer-theme", drawDiagnostics);

    on(byId("integrate-interval"), "click", () => integrate(false));
    on(byId("integrate-velocity"), "click", () => integrate(true));

    function showSampling(data) {
        const first = state.observations.get(data.observation_ids[0]).ordinal;
        byId("sampled-epochs").textContent = Array.from(data.mjd, (mjd, i) => {
            const count = data.channel_count?.[i];
            const channels = data.sampled_channels ? "ch " + data.sampled_channels.join("–") : count + " centers";
            const span = count === 0 ? "No coverage" : `${data.velocity_start[i]} to ${data.velocity_end[i]} km/s`;
            return `E${first + i} · MJD ${mjd} · ${channels} · ${span}`;
        }).join("\n");
        byId("sampling-dialog").showModal();
    }
    on(byId("integration-sampling"), "click", () => showSampling(diagnostics.integrated.data));
    on(byId("light-sampling"), "click", () => {
        const {curves, selectedTrace} = workspaces.light;
        showSampling(curves.find(c => c.uid === selectedTrace).data);
    });

    async function integrate(physical) {
        const plot = diagnostics.integrated;
        const {endpoint, ...epochs} = selectedEpochRange();
        const [velocityMin, velocityMax] = state.selectionBounds?.y ?? fullSelectionBounds().y;
        let lower, upper;
        if (!physical) {
            [lower, upper] = referenceChannels(epochs.firstEpoch - 1);
            if (lower < 1 || upper < lower) {
                actionStatus.textContent = "Choose ordered channel bounds inside the first selected epoch’s velocity coverage.";
                return;
            }
        }
        plot.request?.abort();
        const controller = plot.request = new AbortController();
        const requestSignal = AbortSignal.any([signal, controller.signal]);
        const target = new URL(state.dataset.integration_url, location.href);
        const bounds = physical ? {velocity_min: velocityMin, velocity_max: velocityMax} : {lower, upper};
        target.search = new URLSearchParams({...endpoint, ...bounds, models: 1, integration_model: model.value});
        actionStatus.textContent = "Integrating selected epochs…";
        try {
            const data = await scienceArrays.read(target, {
                kind: physical ? "physical-integrated" : "integrated", models: true,
                datasetId: state.dataset.dataset_id, revision: state.dataset.revision,
                ...epochs, lower, upper, velocityMin, velocityMax,
            }, requestSignal);
            if (requestSignal.aborted) return;
            applyIntegralModel(data);
            plot.data = data;
            byId("integration-sampling").hidden = false;
            byId("collect-diagnostics").disabled = !physical;
            byId("collect-diagnostics").title = physical ? "Use this velocity window and choose dates" :
                "Use Integrate velocity to collect a physical window";
            document.querySelector('[data-export="integrated"]').disabled = false;
            const epochsLabel = `Epochs ${epochs.firstEpoch}–${epochs.lastEpoch}`;
            if (physical) {
                const available = data.channel_count.reduce((count, channels) => count + Number(channels >= 2), 0);
                byId("integration-range").textContent =
                    `${epochsLabel} · ${velocityMin.toFixed(4)} to ${velocityMax.toFixed(4)} km/s · Inclusive native centers · ${available}/${data.mjd.length} integrals available`;
            } else {
                const [a, b] = data.sampled_channels;
                const span = [data.velocity_start[0], data.velocity_end[0]].map(value => value.toFixed(4)).join(" to ");
                byId("integration-range").textContent =
                    `${epochsLabel} · Bounds ${lower}–${upper} (inclusive) · Sampled channels ${a}–${b} · Ref E${epochs.firstEpoch} ${span} km/s`;
            }
            selectView(byId("tab-diagnostics"));
            drawDiagnostics();
            reset.disabled = false;
            actionStatus.textContent = data.warnings.join(" ");
        } catch (error) {
            if (!requestSignal.aborted) actionStatus.textContent = failureText(error);
        }
    }

    function drawPreview(key) {
        const {chart, data} = plots[key];
        const scatter = key === "light";
        const trace = canvasTrace(data, state.polarization, scatter, traceColors()[state.polarization], connectPreview.checked);
        const selection = plotSelection(scatter ? "x" : "y");
        const linked = scatter ? state.epochRange : state.velocityRange;
        const refit = plots[key].refit && (scatter ? data.requested_velocity === state.velocity :
            data.observation.id === state.id);
        let visible = null;
        if (refit && linked) {
            if (scatter) {
                const {edges, representatives} = plots.dynamic.chart.time;
                const cells = plotGeometry.visibleBins(edges, linked);
                if (cells) {
                    visible = [representatives[cells[0]], (representatives[cells[1] + 1] ?? trace.x.length) - 1];
                }
            } else {
                visible = plotGeometry.visibleBins(plotGeometry.edges(trace.x), linked);
            }
        }
        chart.setData([{...trace, id: "preview", name: previewName(key, data)}],
            {x: scatter ? canvasCalendarTime : canvasVelocity, y: {title: amplitudeLabel(data)}}, true, selection, visible || null);
        if (!plots[key].ready || refit) {
            chart.frame.setRange({x: linked, y: null});
            if (refit) plots[key].refit = false;
        }
    }

    on(connectPreview, "change", () => {
        const plot = plots.light;
        if (plot.ready && !plot.node.hidden) {
            plot.chart.setConnected(connectPreview.checked);
        }
    });

    function recolorPreviews() {
        for (const key of ["spectrum", "light"]) {
            const plot = plots[key];
            if (!plot.ready || plot.node.hidden) continue;
            drawPreview(key);
        }
        updateMarkers();
    }

    const curveColors = ["#467fbd", "#bf497a", "#36895a", "#b57521", "#9164bf", "#b14e48"];

    // The manager and exports cover the entire collection. Only the plotted dimension changes.
    function lightDimension(curve) {
        if (isProfile(curve.operation)) return lightPanelGroup(curve).axis;
        return curve.operation === "velocity_integral" ? `Integral (${integralUnit(curve.data)})` : "Amplitude";
    }

    const figure = bindLightPanels(workspaces.light, signal, canvasCalendarTime,
        (curve, connected) => ({
            ...canvasTrace(curve.data, curve.polarization, true, curve.color, connected, curve.operation),
            name: curve.name, detail: curve.detail, id: curve.uid, operation: curve.operation,
        }), error => { actionStatus.textContent = failureText(error); });

    on(lightGroup, "change", () => {
        workspaces.light.group = lightGroup.value;
        workspaces.light.dirty = true;
        actionStatus.textContent = "";
        renderWorkspace("light");
    });

    function collectCurve(workspace, data, polarization, name, operation) {
        const used = new Set(workspace.curves.map(curve => curve.color));
        const color = curveColors.find(value => !used.has(value)) ?? curveColors[workspace.curves.length % curveColors.length];
        const curve = {data, polarization, name, operation, color, uid: String(nextCurveId++)};
        workspace.curves.push(curve);
        if (workspace === workspaces.light) {
            const {unit, title} = lightPanelGroup(curve);
            const quantity = operation === "single_velocity" ? title + " · " : "";
            const available = scienceArrays.values(data, polarization, operation).reduce((n, y) => n + Number.isFinite(y), 0);
            const count = data.mjd.length;
            const coverage = detailed => curveDates(data.mjd[0], data.mjd.at(-1), detailed) +
                ` · ${count} obs.` + (available === count ? "" : ` · ${available} available`);
            const prefix = `${quantity}${name} · ${unit} · `;
            curve.name = prefix + coverage(false);
            curve.detail = prefix + coverage(true);
            workspace.group = lightDimension(curve);
            // A new curve changes the default fit, but never a user's manual zoom.
            const camera = lightCameras.get(workspace.group);
            if (camera) camera.defaults = null;
        }
        workspace.dirty = true;
    }

    function updateRemovalControl(workspace) {
        const count = workspace.marked.size;
        removeSelected.disabled = !count;
        removeSelected.textContent = count ? `Remove selected (${count})` : "Remove selected";
    }

    function renderTraceManager(workspace) {
        const focused = traceList.contains(document.activeElement) ? document.activeElement : null;
        const rows = workspace.curves.map(({uid, name, detail, color, operation, polarization}) => {
            const row = document.createElement("li");
            const label = workspace === workspaces.light ? numberedCurve(uid, name) : name;
            const description = workspace === workspaces.light ? label : `${name} (trace ${uid})`;
            const trace = document.createElement("label");
            const selection = document.createElement("input");
            selection.type = "radio";
            selection.name = "selected-trace";
            selection.setAttribute("aria-label", `Active trace: ${description}`);
            selection.value = uid;
            selection.checked = workspace.selectedTrace === uid;
            const swatch = document.createElement("span");
            swatch.className = "trace-swatch";
            swatch.style.backgroundColor = color;
            swatch.setAttribute("aria-hidden", "true");
            trace.append(selection, swatch, label);
            if (detail) trace.title = numberedCurve(uid, detail);

            const visibility = document.createElement("label");
            const checkbox = document.createElement("input");
            checkbox.type = "checkbox";
            checkbox.value = uid;
            checkbox.checked = !workspace.hidden.has(uid);
            checkbox.setAttribute("aria-label", `Show ${description}`);
            visibility.append(checkbox, "Visible");
            const removal = document.createElement("label");
            const mark = document.createElement("input");
            mark.type = "checkbox";
            mark.name = "remove-trace";
            mark.value = uid;
            mark.checked = workspace.marked.has(uid);
            mark.setAttribute("aria-label", `Select for removal: ${description}`);
            removal.append(mark, "Remove");
            const controls = document.createElement("div");
            controls.className = "preview-toolbar";
            if (operation === "spectrum") {
                const pol = document.createElement("select");
                pol.className = "control";
                pol.setAttribute("aria-label", `Polarization of ${description}`);
                pol.dataset.trace = uid;
                for (const value of ["I", "V", "LHC", "RHC"]) pol.add(new Option(value, value));
                pol.value = polarization;
                controls.append(pol);
            }
            controls.append(visibility, removal);
            row.append(trace, controls);
            return row;
        });
        traceList.replaceChildren(...rows);
        byId("trace-manager-heading").textContent = rows.length ? "Active trace" : "No curves added";
        updateRemovalControl(workspace);
        if (focused) {
            const replacement = focused.dataset.trace
                ? traceList.querySelector(`select[data-trace="${focused.dataset.trace}"]`)
                : [...traceList.querySelectorAll("input")].find(input =>
                    input.value === focused.value && input.name === focused.name);
            (replacement ?? traceManager.querySelector("[popovertargetaction=hide]")).focus({preventScroll: true});
        }
    }

    function selectTrace(workspace, uid) {
        if (workspace === workspaces.light && workspace.selectedTrace !== uid) periodicity.invalidate();
        workspace.selectedTrace = uid;
        if (workspace.chart) workspace.chart.selectedTrace = uid;
    }

    on(panels, "click", event => {
        const key = event.target.closest(".light-key");
        if (!key) return;
        const workspace = workspaces.light;
        const uid = key.dataset.source;
        if (!workspace.curves.some(curve => curve.uid === uid)) return;
        selectTrace(workspace, uid);
        updatePeriodicityControl();
        workspace.chart?.frame.schedule();
        figure.refresh();
    });

    on(traceList, "change", event => {
        const workspace = workspaces[panels.dataset.view];
        const {type, name, value, checked} = event.target;
        if (event.target.dataset.trace) {
            const curve = workspace.curves.find(item => item.uid === event.target.dataset.trace);
            const {ordinal} = state.observations.get(curve.data.observation.id);
            curve.data.amplitude = {[value]: nativeMap.samples.row(value, ordinal - 1)};
            curve.name = curve.name.slice(0, -curve.polarization.length) + value;
            curve.polarization = value;
            workspace.dirty = true;
            renderWorkspace("spectrum", {preserveRange: true});
            return;
        }
        if (name === "remove-trace") {
            if (checked) workspace.marked.add(value);
            else workspace.marked.delete(value);
            updateRemovalControl(workspace);
            return;
        }
        if (type === "radio") {
            selectTrace(workspace, value);
            if (workspace === workspaces.light) {
                updatePeriodicityControl();
                const group = lightDimension(workspace.curves.find(curve => curve.uid === value));
                if (group !== workspace.group) {
                    workspace.group = group;
                    workspace.dirty = true;
                    renderWorkspace("light");
                }
            }
        } else {
            if (checked) workspace.hidden.delete(value);
            else workspace.hidden.add(value);
            if (workspace === workspaces.light) updatePeriodicityControl();
            if (actionStatus.textContent === noVisibleSamples) actionStatus.textContent = "";
        }
        workspace.chart?.frame.schedule();
        if (workspace === workspaces.light) figure.refresh();
        else updateComparison();
    });

    function updatePeriodicityControl() {
        const {curves, selectedTrace} = workspaces.light;
        const active = curves.find(curve => curve.uid === selectedTrace);
        byId("light-sampling").hidden = !active?.data.velocity_start;
        byId("profile-open").disabled = byId("profile-open").hidden = !active || !isProfile(active.operation);
        workspaces.light.intervalURL = state.dataset?.integration_url;
        const disabled = !active || !scienceArrays.values(active.data, active.polarization, active.operation).some(Number.isFinite);
        const hidden = workspaces.light.hidden.has(selectedTrace);
        const status = (hidden ? " · Hidden" : "") + (disabled ? " · No available samples" : "");
        analyzePeriodicity.title = active ? numberedCurve(active.uid, active.detail) + status : "";
        byId("light-source").textContent = active ? "Analysis · " + numberedCurve(active.uid, active.name) + status : "No analysis source selected";
        byId("light-source").title = analyzePeriodicity.title;
        analyzePeriodicity.disabled = disabled;
        if (disabled) {
            analyzePeriodicityControl.tabIndex = 0;
            analyzePeriodicityControl.setAttribute("aria-describedby", "analyze-periodicity-hint");
        } else {
            analyzePeriodicityControl.removeAttribute("tabindex");
            analyzePeriodicityControl.removeAttribute("aria-describedby");
        }
    }

    on(analyzePeriodicity, "click", () => {
        const {curves, selectedTrace} = workspaces.light;
        const curve = curves.find(({uid}) => uid === selectedTrace);
        if (curve) {
            if (traceManager.matches(":popover-open")) traceManager.hidePopover();
            periodicity.open({...curve, name: numberedCurve(curve.uid, curve.name), detail: numberedCurve(curve.uid, curve.detail)}, state.dataset);
        }
    });

    const compare = byId("compare");
    const comparison = byId("comparison");
    const reference = byId("compare-velocity");
    const edgeChannels = Number(comparison.dataset.edgeChannels);
    const comparisonRows = byId("compare-rows");
    comparison.hidden = true;
    compare.setAttribute("aria-expanded", "false");
    reference.value = "";
    comparisonRows.replaceChildren();

    function updateComparison() {
        const {chart, curves, hidden} = workspaces.spectrum;
        if (!comparison.hidden) chart?.frame.schedule(false);
        if (!curves.length) {
            comparison.hidden = true;
            compare.setAttribute("aria-expanded", "false");
        }
        if (comparison.hidden) {
            comparisonRows.replaceChildren();
            return;
        }
        const requested = reference.valueAsNumber;
        const visible = curves.filter(curve => !hidden.has(curve.uid));
        const units = new Set(visible.map(curve => curve.data.amplitude_unit.unit));
        const valid = Number.isFinite(requested);
        byId("compare-status").textContent = !valid ? "Enter a finite velocity." :
            !visible.length ? "No visible spectra." :
            units.has(null) || units.size > 1 ? "Units differ or are unknown. Compare only like units." :
            `${visible.length} visible`;
        const rows = valid ? visible.map(({data, polarization, uid, color}) => {
            const row = document.createElement("tr");
            const cell = value => {
                const td = row.insertCell();
                td.textContent = value;
                return td;
            };
            const swatch = document.createElement("span");
            swatch.className = "trace-swatch";
            swatch.style.backgroundColor = color;
            cell(uid).prepend(swatch);
            const {observation, epoch_range: range} = data;
            const identity = cell(observation ? observation.utc : `Mean · epochs ${range.first_epoch}–${range.last_epoch}`);
            const detail = document.createElement("div");
            detail.className = "muted";
            detail.textContent = observation?.id ?? `${range.first.id} … ${range.last.id}`;
            identity.append(detail);
            cell(polarization);
            const sample = scienceArrays.compareNative(data, polarization, requested, edgeChannels);
            cell(sample.channel ?? "—");
            cell(reference.value);
            cell(sample.actual ?? "—");
            cell(sample.delta ?? "—");
            cell(sample.reason ?? sample.amplitude);
            cell(sample.unit);
            return row;
        }) : [];
        comparisonRows.replaceChildren(...rows);
    }

    on(compare, "click", () => {
        comparison.hidden = !comparison.hidden;
        compare.setAttribute("aria-expanded", String(!comparison.hidden));
        workspaces.spectrum.chart?.frame.schedule(false);
        if (!comparison.hidden) {
            if (!reference.value) reference.value = state.velocity ?? workspaces.spectrum.curves[0].data.velocity[0];
            reference.focus();
            reference.select();
        }
        updateComparison();
    });
    on(reference, "input", updateComparison);

    const comparisonOptions = {
        clickX(velocity) {
            if (comparison.hidden) return;
            reference.value = velocity;
            updateComparison();
        },
        overlay(frame, ink) {
            if (comparison.hidden || !Number.isFinite(reference.valueAsNumber)) return;
            const x = frame.x.toPixel(reference.valueAsNumber);
            if (x < frame.rect.left || x > frame.rect.right) return;
            ink.save();
            ink.strokeStyle = frame.colors.foreground;
            ink.setLineDash([5, 3]);
            ink.beginPath();
            ink.moveTo(x, frame.rect.top);
            ink.lineTo(x, frame.rect.bottom);
            ink.stroke();
            ink.restore();
        },
    };

    function renderWorkspace(key, {preserveRange = false} = {}) {
        const workspace = workspaces[key];
        const {tools, curves} = workspace;
        const legend = tools.querySelector("[data-legend]");
        let plotted = curves;
        if (key === "light") {
            const groups = new Set(curves.map(lightDimension));
            for (const group of lightCameras.keys()) if (!groups.has(group)) lightCameras.delete(group);
            if (!groups.has(workspace.group)) workspace.group = groups.values().next().value;
            lightGroup.replaceChildren(...Array.from(groups, group => new Option(group, group)));
            lightGroup.value = workspace.group ?? "";
            byId("light-group-label").hidden = figure.multi() || groups.size < 2;
            tools.querySelector("[data-export]").textContent = groups.size > 1 ? "Export all…" : "Export…";
            plotted = curves.filter(curve => lightDimension(curve) === workspace.group);
        }
        for (const control of tools.querySelectorAll("button, input")) control.disabled = !curves.length;
        if (key === "light") {
            updatePeriodicityControl();
            if (workspace.dirty) figure.sync();
        }
        tools.querySelector("[data-count]").textContent = curves.length
            ? `${curves.length} curve${curves.length === 1 ? "" : "s"}` : "No curves added";
        if (panels.dataset.view === key && traceManager.matches(":popover-open")) renderTraceManager(workspace);
        else if (!traceManager.matches(":popover-open")) traceList.replaceChildren();
        if (key === "spectrum") updateComparison();
        if (!workspace.dirty || panels.dataset.view !== key) return;
        workspace.dirty = false;
        try {
            workspace.node.hidden = key === "light" && figure.multi();
            const scatter = key === "light";
            const connected = scatter && tools.querySelector("[data-connect]").checked;
            const traces = plotted.map(({data, polarization, name, detail, uid, color, operation, interval}) => ({
                ...canvasTrace(data, polarization, scatter, color, connected, operation),
                name, detail, id: uid, operation, interval,
            }));
            const chart = workspace.chart ??= new LinePlot(workspace.node, {
                ...(scatter ? lightPlotOptions(error => failWorkspace(workspace, error), signal) : comparisonOptions),
                hidden: workspace.hidden, fitValidPairs: true, error: error => failWorkspace(workspace, error),
                resetRanges: () => {
                    const ranges = chart.visibleRanges();
                    if (ranges.x && ranges.y) return ranges;
                    actionStatus.textContent = noVisibleSamples;
                    return null;
                },
            });
            chart.frame.tooltip.hidden = true;
            chart.selectedTrace = workspace.selectedTrace;
            workspace.node.scientificPlot = chart;
            const labels = new Set(plotted.map(curve => {
                if (isProfile(curve.operation)) return lightDimension(curve);
                return curve.operation === "velocity_integral"
                    ? `Integrated flux density (${integralUnit(curve.data)})` : amplitudeLabel(curve.data);
            }));
            const title = labels.size > 1 ? "Amplitude (units vary)" : labels.values().next().value || "Amplitude";
            chart.setTraces(traces, {x: scatter ? canvasCalendarTime : canvasVelocity, y: {title}}, legend.checked);
            if (scatter && workspace.drawnGroup !== workspace.group) {
                const {frame} = chart;
                if (curves.some(curve => lightDimension(curve) === workspace.drawnGroup)) {
                    lightCameras.set(workspace.drawnGroup, {manual: {...frame.manual}, defaults: frame.defaults});
                }
                workspace.drawnGroup = workspace.group;
                const camera = lightCameras.get(workspace.group);
                if (camera?.defaults) frame.setDefaults(camera.defaults, frame.labels);
                else chart.fit();
                frame.setRange({x: null, y: null, ...camera?.manual});
            } else if (!preserveRange && (scatter || comparison.hidden)) chart.fit();
            if (!curves.length) chart.frame.setRange({x: null, y: null});
            chart.frame.draw();
            workspace.ready = true;
            reset.disabled = false;
        } catch (error) {
            failWorkspace(workspace, error);
        }
    }

    function removeCurves(key, uids) {
        const workspace = workspaces[key];
        const removed = new Set(uids);
        if (!removed.size) return;
        workspace.curves = workspace.curves.filter(curve => !removed.has(curve.uid));
        for (const uid of removed) {
            workspace.hidden.delete(uid);
            workspace.marked.delete(uid);
        }
        if (key === "light") periodicity.invalidate(removed);
        if (removed.has(workspace.selectedTrace)) workspace.selectedTrace = null;
        workspace.dirty = true;
        actionStatus.textContent = "";
        renderWorkspace(key, {preserveRange: workspace.curves.length > 0});
    }

    on(removeSelected, "click", () => {
        const key = panels.dataset.view;
        const {curves, marked} = workspaces[key];
        const first = curves.findIndex(curve => marked.has(curve.uid));
        if (first < 0) return;
        removeCurves(key, marked);
        const inputs = traceList.querySelectorAll("[name=remove-trace]");
        (inputs[Math.min(first, inputs.length - 1)] ?? traceManager.querySelector("[popovertargetaction=hide]")).focus();
    });

    for (const [key, workspace] of Object.entries(workspaces)) {
        const manageTraces = workspace.tools.querySelector("[popovertarget]");
        on(manageTraces, "click", () => {
            if (!traceManager.matches(":popover-open")) renderTraceManager(workspace);
        });
        on(workspace.tools.querySelector("[data-remove]"), "click", () => {
            if (workspace.curves.length) removeCurves(key, [workspace.curves.at(-1).uid]);
        });
        on(workspace.tools.querySelector("[data-clear]"), "click", () => clearCollection(key, workspace));
        on(workspace.tools.querySelector("[data-legend]"), "change", event => {
            workspace.chart.showLegend = event.target.checked;
            if (key === "light") figure.refresh();
            workspace.chart.frame.schedule();
        });
        const connect = workspace.tools.querySelector("[data-connect]");
        if (connect) on(connect, "change", event => {
            if (workspace.ready && workspace.curves.length) {
                workspace.chart.setConnected(event.target.checked);
                if (key === "light") figure.refresh();
            }
        });
    }

    function clearCollection(key, workspace) {
        workspace.generation++;
        for (const request of workspace.requests) request.abort();
        workspace.requests.clear();
        if (key === "light") periodicity.invalidate();
        workspace.curves.length = 0;
        workspace.hidden.clear();
        workspace.marked.clear();
        workspace.selectedTrace = null;
        actionStatus.textContent = "";
        workspace.dirty = true;
        renderWorkspace(key);
    }

    function applyRotation({dataset_url, revision, patches, rotation}) {
        const data = state.dataset;
        const rebase = path => path.replace(data.revision, revision);
        for (const key of Object.keys(data)) if (key.endsWith("_url")) data[key] = rebase(data[key]);
        for (const key of Object.keys(data.export_urls)) data.export_urls[key] = rebase(data.export_urls[key]);
        for (const item of data.observations) {
            item.spectrum_url = rebase(item.spectrum_url);
            state.observations.get(item.id).spectrum_url = item.spectrum_url;
        }
        const form = byId("archive-flags").querySelector("form");
        form.action = rebase(form.action);
        document.querySelectorAll("input[name=revision]").forEach(input => input.value = revision);
        url = byId("viewer").dataset.datasetUrl = dataset_url;
        nativeMap.revision = data.revision = revision;
        data.rotation = rotation;
        for (const patch of patches) {
            nativeMap.samples.patch(patch);
            ["I", "V", "LHC", "RHC"].forEach((pol, i) => {
                nativeMap.rms[pol][patch.index] = patch.rms[i] ?? NaN;
                nativeMap.color_rms[pol][patch.index] = patch.color[i] ?? NaN;
            });
        }
        closeMenu();
        for (const [key, workspace] of Object.entries(workspaces)) clearCollection(key, workspace);
        for (const plot of Object.values(diagnostics)) {
            plot.request?.abort();
            plot.chart?.dispose();
            plot.node.scientificPlot = plot.chart = plot.data = null;
        }
        diagnosticRange = null;
        for (const kind of ["rms", "tsys", "diagnostics", "integrated"])
            document.querySelectorAll('[data-export="' + kind + '"]').forEach(button => button.disabled = true);
        byId("collect-diagnostics").disabled = true;
        for (const id of ["diagnostic-epochs", "diagnostics-status", "tsys-status", "trace-manager-list"])
            byId(id).replaceChildren();
        byId("integration-sampling").hidden = true;
        byId("integration-range").textContent = "Use an integration action in Dynamic Spectrum.";
        loadMatrix();
        const active = state.observations.get(state.id);
        if (plots.spectrum.data?.observation.id !== state.id || patches.some(p => p.index + 1 === active.ordinal)) {
            refresh("spectrum", active.spectrum_url, state.id, result => {
                showMetadata(result);
                if (state.velocity === null) selectChannel(Math.floor(result.velocity.length / 2), result.velocity);
                else resolveSelection(result.velocity);
            });
        }
        if (state.velocity !== null) refresh("light", curveEndpoint(state.velocity), state.velocity, showChannel);
        if (panels.dataset.view === "diagnostics") loadDiagnostics();
    }

    function curveEndpoint(velocity) {
        const endpoint = new URL(state.dataset.light_curve_url, location.href);
        endpoint.searchParams.set("velocity", velocity);
        endpoint.searchParams.set("layout", "native");
        return endpoint;
    }

    const intervalDialog = byId("velocity-average-dialog");
    const intervalForm = byId("velocity-average-form");
    const intervalFrom = intervalForm.elements.lower;
    const intervalTo = intervalForm.elements.upper;
    const intervalSubmit = intervalForm.querySelector("[type=submit]");
    const averageExport = intervalForm.querySelector("[data-export]");
    const intervalStatus = byId("velocity-average-status");
    let intervalRequest;

    function readIntervalBounds() {
        // Round-trip the native center text exactly, including values at an inclusive boundary.
        const from = Number(intervalFrom.value || NaN);
        const to = Number(intervalTo.value || NaN);
        if (!Number.isFinite(from) || !Number.isFinite(to) || from > to) {
            intervalStatus.textContent = "Enter finite From and To velocities with From at or below To.";
            return null;
        }
        intervalStatus.textContent = "";
        return {velocity_min: from, velocity_max: to};
    }

    const integralOptions = byId("integral-options");
    on(integralOptions, "change", () => {
        if (!intervalRequest) intervalStatus.textContent = "";
    });
    on(openVelocityAverage, "click", () => openInterval(false));
    on(byId("open-velocity-integral"), "click", () => openInterval(true));

    on(byId("collect-diagnostics"), "click", () => openInterval(true, diagnostics.integrated.data));

    function openInterval(integral, source = null) {
        intervalRequest?.abort();
        intervalForm.reset();
        intervalTime.reset();
        intervalStatus.textContent = "";
        intervalSubmit.disabled = averageExport.disabled = false;
        integralOptions.hidden = integralOptions.disabled = !integral;
        averageExport.hidden = false;
        byId("velocity-average-heading").textContent = integral ? "Add flux and profile light curves" : "Average over velocity";
        if (integral) {
            intervalForm.elements.polarization.value = source ? diagnosticPol.value : state.polarization;
            [intervalFrom.value, intervalTo.value] = source?.velocity_bounds ?? state.selectionBounds?.y ?? fullSelectionBounds().y;
            intervalDialog.showModal();
            return;
        }
        const spectrum = plots.spectrum.data;
        const axis = spectrum?.observation.id === state.id ? spectrum.velocity
            : plots.dynamic.chart?.rows[activeIndex()]?.centers;
        const channel = axis && state.velocity !== null ? plotGeometry.nativeChannel(axis, state.velocity) : -1;
        if (channel >= 0) {
            intervalFrom.value = axis[Math.max(0, channel - 1)];
            intervalTo.value = axis[Math.min(axis.length - 1, channel + 1)];
        }
        intervalDialog.showModal();
    }
    on(byId("cancel-velocity-average"), "click", () => intervalDialog.close());
    on(intervalDialog, "close", () => {
        if (!intervalDialog.open) intervalRequest?.abort();
    });
    on(intervalForm, "submit", async event => {
        event.preventDefault();
        if (intervalSubmit.disabled) return;
        const bounds = readIntervalBounds();
        if (!bounds) return;
        const {velocity_min: velocityMin, velocity_max: velocityMax} = bounds;
        const integral = !integralOptions.disabled;
        const fields = intervalForm.elements;
        const span = intervalTime.read();
        if (!span) return;
        const quantities = integral ? new FormData(intervalForm).getAll("quantity") : ["velocity_average"];
        if (!quantities.length) {
            intervalStatus.textContent = "Choose at least one quantity.";
            return;
        }
        const {endpoint, ...epochs} = selectedEpochRange(...span);
        const target = new URL(integral ? state.dataset.integration_url : state.dataset.velocity_average_url, location.href);
        const polarization = integral ? fields.polarization.value : state.polarization;
        const profile = quantities.some(isProfile) ? polarization : undefined;
        const existing = diagnostics.integrated.data;
        const reuse = integral && existing && !existing.channel_bounds && existing.dataset_id === state.dataset.dataset_id &&
            existing.revision === state.dataset.revision && existing.epoch_range.first.id === endpoint.first &&
            existing.epoch_range.last.id === endpoint.last && existing.velocity_bounds[0] === velocityMin &&
            existing.velocity_bounds[1] === velocityMax;
        const profileOnly = profile && (reuse || !quantities.includes("velocity_integral"));
        const resultPol = profileOnly ? undefined : polarization;
        target.search = new URLSearchParams({...endpoint, ...bounds, ...(profile ? {profile} : {}),
            ...(integral && !profileOnly ? {models: 1, integration_model: model.value} : {}),
            ...(profileOnly ? {profile_only: 1} : {result_pol: polarization})});
        const workspace = workspaces.light;
        const generation = workspace.generation;
        const controller = new AbortController();
        intervalRequest = controller;
        workspace.requests.add(controller);
        const requestSignal = AbortSignal.any([signal, controller.signal]);
        intervalTime.field.disabled = intervalSubmit.disabled = averageExport.disabled = true;
        intervalStatus.textContent = integral ? "Integrating native channels…" : "Averaging native channels…";
        try {
            const data = reuse && !profile ? existing : await scienceArrays.read(target, {
                kind: profileOnly ? "physical-profile" : integral ? "physical-integrated" : "velocity-average",
                resultPol, profile, models: integral && !profileOnly,
                datasetId: state.dataset.dataset_id, revision: state.dataset.revision,
                ...epochs, velocityMin, velocityMax,
            }, requestSignal);
            if (requestSignal.aborted || !intervalDialog.open || workspace.generation !== generation) return;
            const counts = [];
            for (const operation of quantities) {
                const label = operation === "peak_velocity" ? "Peak velocity (Vmax)" : profileLabels[operation] ?? "Integral";
                const name = integral
                    ? `${label} · ${polarization} · [${velocityMin}, ${velocityMax}] km/s`
                    : `Mean · ${velocityMin} to ${velocityMax} km/s · ${polarization}`;
                const source = reuse && operation === "velocity_integral" ? existing : data;
                if (operation === "velocity_integral") applyIntegralModel(source);
                collectCurve(workspace, source, polarization, name, operation);
                const values = scienceArrays.values(source, polarization, operation);
                counts.push(`${label}${operation === "velocity_integral" ? " · " + source.errorSummary : ""} ${values.reduce((n, v) => n + Number.isFinite(v), 0)}/${values.length}`);
            }
            if (data.profile_status) {
                const rejected = data.profile_status.filter(status => status === "below_5sigma").length;
                const unknown = data.profile_status.filter(status => status === "missing_rms").length;
                if (rejected) counts.push(`${rejected} below 5σ`);
                if (unknown) counts.push(`${unknown} missing RMS`);
            }
            actionStatus.textContent = integral
                ? `Valid epochs · ${counts.join(" · ")} ${data.warnings.join(" ")}`
                : data.warnings.join(" ") || "Averaged light curve added.";
            intervalDialog.close();
            renderWorkspace("light");
        } catch (error) {
            if (!requestSignal.aborted && intervalDialog.open) intervalStatus.textContent = failureText(error);
        } finally {
            workspace.requests.delete(controller);
            if (intervalRequest === controller) {
                intervalRequest = null;
                intervalTime.field.disabled = false;
                intervalTime.read();
            }
        }
    });

    function closeMenu() {
        menu.hidden = true;
        menuSelection = null;
    }

    function openMenu(event) {
        const matrix = plots.dynamic.data;
        if (matrix?.polarization !== state.polarization || state.velocity === null) return;
        event.preventDefault();
        menuSelection = {
            datasetId: state.dataset.dataset_id, revision: state.dataset.revision,
            id: state.id, polarization: state.polarization,
            velocity: state.velocity,
        };
        byId("flag-selected").disabled = state.observationIds.length <= 1;
        byId("flag-selected").title = state.observationIds.length <= 1
            ? "Keep at least one observation active" : state.observations.get(state.id).filename;
        menu.hidden = false;
        menu.style.left = `${Math.max(4, Math.min(event.clientX, window.innerWidth - menu.offsetWidth - 4))}px`;
        menu.style.top = `${Math.max(4, Math.min(event.clientY, window.innerHeight - menu.offsetHeight - 4))}px`;
        menu.querySelector("button").focus({preventScroll: true});
    }

    on(byId("flag-selected"), "click", () => {
        const selected = menuSelection;
        closeMenu();
        if (selected?.revision === state.dataset.revision && state.observationIds.length > 1) {
            observationFlags.exclude(selected.id);
        }
    });
    const sampleDialog = byId("sample-dialog");
    let sampleTarget;
    on(byId("cancel-sample"), "click", () => sampleDialog.close());
    on(byId("sample-form"), "submit", event => {
        event.preventDefault();
        const span = sampleTime.read();
        if (!span) return;
        sampleDialog.close();
        addSample("light", sampleTarget, selectedEpochRange(...span));
    });
    on(menu, "click", event => {
        const key = event.target.closest("[data-add]")?.dataset.add;
        if (!key || !menuSelection) return;
        const selected = menuSelection;
        closeMenu();
        if (key === "spectrum") return addSample(key, selected);
        sampleTarget = selected;
        sampleTime.reset();
        byId("sample-heading").textContent = `Add ${selected.velocity.toFixed(4)} km/s · ${selected.polarization}`;
        sampleDialog.showModal();
    });

    async function addSample(key, selected, epochs) {
        const workspace = workspaces[key];
        const generation = workspace.generation;
        const request = new AbortController();
        workspace.requests.add(request);
        const isSpectrum = key === "spectrum";
        const title = isSpectrum ? "Single Spectrum View" : "Light Curve View";
        actionStatus.textContent = `Adding curve to ${title}…`;
        try {
            const preview = plots[key].data;
            const current = isSpectrum ? preview?.observation.id === selected.id :
                preview?.requested_velocity === selected.velocity;
            let data;
            if (!isSpectrum && epochs.observationIds.length !== state.observationIds.length) {
                const url = curveEndpoint(selected.velocity);
                for (const [k, v] of Object.entries(epochs.endpoint)) url.searchParams.set(k, v);
                url.searchParams.set("transport", "circular");
                data = await scienceArrays.read(url, {kind: "physical-light", circular: true,
                    datasetId: selected.datasetId, revision: selected.revision, observationIds: epochs.observationIds,
                    velocity: selected.velocity}, AbortSignal.any([signal, request.signal]));
            } else {
                data = current ? preview : await readArrays(key, isSpectrum ? state.observations.get(selected.id).spectrum_url
                    : curveEndpoint(selected.velocity), isSpectrum ? selected.id : selected.velocity, request.signal);
            }
            if (signal.aborted || request.signal.aborted || workspace.generation !== generation || data.dataset_id !== selected.datasetId ||
                data.revision !== selected.revision) return;
            const label = isSpectrum ? `[${state.observations.get(selected.id).ordinal - 1}] ${data.observation.utc}` : previewName("light", data, 4);
            // Never retain a preview's mutable Stokes scratch in a collected trace.
            const {samples, ...snapshot} = data;
            const pol = selected.polarization;
            const values = samples.values(pol);
            snapshot.amplitude = {[pol]: pol === "I" || pol === "V" ? values.slice() : values};
            collectCurve(workspace, snapshot, pol, `${label} · ${pol}`,
                isSpectrum ? "spectrum" : "single_velocity");
            actionStatus.textContent = `Curve added to ${title}.`;
            renderWorkspace(key);
        } catch (error) {
            if (!signal.aborted && !request.signal.aborted && workspace.generation === generation) {
                actionStatus.textContent = failureText(error);
            }
        } finally {
            workspace.requests.delete(request);
        }
    }
    on(document, "pointerdown", event => {
        if (!menu.hidden && !menu.contains(event.target)) closeMenu();
        if (rangeMenu.open && !rangeMenu.contains(event.target)) rangeMenu.open = false;
    });
    function placePopup(control, items) {
        const anchor = control.getBoundingClientRect();
        const left = Math.max(4, Math.min(anchor.left, window.innerWidth - items.offsetWidth - 4));
        const top = anchor.bottom + items.offsetHeight + 4 <= window.innerHeight
            ? anchor.bottom : Math.max(4, anchor.top - items.offsetHeight);
        items.style.left = `${left}px`;
        items.style.top = `${top}px`;
    }
    for (const group of panels.querySelectorAll(".tool-options")) {
        on(group, "toggle", () => {
            if (group.matches(":popover-open")) placePopup(group.previousElementSibling, group);
        });
        on(group, "click", event => {
            if (event.target.closest("button")) group.hidePopover();
        });
    }
    on(rangeMenu, "toggle", () => {
        if (rangeMenu.open) placePopup(rangeSummary, rangeSummary.nextElementSibling);
    });
    on(traceManager, "toggle", () => {
        if (traceManager.matches(":popover-open")) {
            placePopup(workspaces[panels.dataset.view].tools.querySelector("[popovertarget]"), traceManager);
        }
    });
    on(document, "keydown", event => {
        if (event.key !== "Escape") return;
        if (!menu.hidden) {
            closeMenu();
            plots.dynamic.node.focus({preventScroll: true});
            event.preventDefault();
        } else if (rangeMenu.open) {
            rangeMenu.open = false;
            rangeSummary.focus();
            event.preventDefault();
        }
    });
    for (const type of ["resize", "scroll"]) on(window, type, () => {
        closeMenu();
        rangeMenu.open = false;
        for (const group of panels.querySelectorAll(".tool-options:popover-open")) placePopup(group.previousElementSibling, group);
        if (traceManager.matches(":popover-open")) {
            placePopup(workspaces[panels.dataset.view].tools.querySelector("[popovertarget]"), traceManager);
        }
    }, {passive: true});

    function showMetadata(data) {
        const table = document.createElement("table");

        for (const [key, value] of Object.entries(data.metadata)) {
            const row = table.insertRow();
            const label = document.createElement("th");
            label.scope = "row";
            label.textContent = key.startsWith("RMS ")
                ? `${noiseLabel(data)} ${key.slice(4)}`
                : key;
            row.append(label);
            const cell = row.insertCell();
            cell.textContent = value;
            cell.tabIndex = 0;
            cell.addEventListener("click", () => {
                table.querySelector("[aria-selected=true]")?.removeAttribute("aria-selected");
                cell.setAttribute("aria-selected", "true");
                cell.focus();
            });
            cell.addEventListener("focus", () => {
                table.querySelector("[aria-selected=true]")?.removeAttribute("aria-selected");
                cell.setAttribute("aria-selected", "true");
            });
        }
        byId("header-table-container").replaceChildren(table);
        byId("properties-filename").textContent = data.observation.filename;
        openProperties.disabled = false;
        byId("active-filename-badge").textContent = data.observation.filename;
    }

    function resolveSelection(axis = plots.dynamic.chart?.rows[activeIndex()]?.centers) {
        const index = axis && state.velocity !== null ? plotGeometry.nativeChannel(axis, state.velocity) : -1;
        state.channel = index >= 0 ? index : null;
    }

    function showChannel(data) {
        if (data?.requested_velocity !== state.velocity) return;
        const index = activeIndex();
        const channel = data.native_channel[index];
        const requested = state.velocity.toFixed(4);
        readout.textContent = Number.isFinite(channel)
            ? `Channel ${channel} · ${data.native_velocity[index].toFixed(4)} km/s · Requested ${requested} km/s`
            : `No coverage at ${requested} km/s for this observation`;
    }

    function selectObservation(id) {
        const observation = state.observations.get(id);
        if (!observation || (id === state.id && plots.spectrum.status.dataset.error === undefined)) return;
        openProperties.disabled = true;
        state.id = id;
        rotation.render();
        const [date, time = "00:00:00"] = observation.utc.trim().replace(/Z$/, "").split("T");
        byId("observation-readout").textContent =
            `${observation.source} · ${date} ${time} UTC · MJD ${observation.mjd.toFixed(5)}`;
        resolveSelection();
        showChannel(plots.light.data);
        updateMarkers();
        refresh("spectrum", observation.spectrum_url, id, data => {
            showMetadata(data);
            if (state.velocity === null) selectChannel(Math.floor(data.velocity.length / 2), data.velocity);
            else resolveSelection(data.velocity);
        });
    }

    function selectChannel(channel, axis) {
        const velocity = axis?.[channel];
        if (!Number.isInteger(channel) || !Number.isFinite(velocity)) return;
        state.channel = channel;
        const reload = state.velocity !== velocity || plots.light.status.dataset.error !== undefined;
        state.velocity = velocity;
        updateMarkers();
        if (!reload) {
            showChannel(plots.light.data);
            return;
        }
        readout.textContent = "Reading channel…";
        refresh("light", curveEndpoint(velocity), velocity, showChannel);
    }

    if (!previous) {
        for (const name of Object.keys(dynamicColorScale.palettes)) colorPalette.add(new Option(name));
        try {
            const saved = localStorage.getItem("viewer-color-palette");
            if (Object.hasOwn(dynamicColorScale.palettes, saved)) colorPalette.value = saved;
            logColors.checked = localStorage.getItem("viewer-log-colors") === "true";
        } catch { /* The active workspace works with browser storage disabled. */ }
    }
    for (const input of [logColors, colorPalette]) {
        on(input, "change", () => {
            try {
                localStorage.setItem("viewer-color-palette", colorPalette.value);
                localStorage.setItem("viewer-log-colors", logColors.checked);
            } catch { /* Keep the preference for this page. */ }
            scheduleColorUpdate(0);
        });
    }

    function scheduleColorUpdate(delay = 85) {
        clearTimeout(colorTimer);
        colorTimer = setTimeout(() => {
            const plot = plots.dynamic;
            if (!plot.ready || plot.node.hidden) return;
            const drag = plot.chart.frame.drag;
            // A clamped pan has no range change or release update to replace this timer.
            if (drag && (drag.mode !== "pan" || drag.panned)) return;
            try {
                plot.chart.normalize(colorPalette.value, logColors.checked);
            } catch (error) {
                failPlot("dynamic", error);
            }
        }, delay);
    }

    on(maskGaps, "change", () => {
        plots.dynamic.chart.setGapMask(maskGaps.checked);
        scheduleColorUpdate(0);
    });

    async function loadMatrix() {
        const plot = plots.dynamic;
        const endpoint = new URL(state.dataset.dynamic_url, location.href);
        if (plot.loading) return;
        plot.loading = true;
        endpoint.searchParams.set("transport", "circular");
        endpoint.searchParams.set("layout", "native");
        const request = plot.request = new AbortController();
        plot.status.textContent = "Loading…";
        setPlotControls("dynamic", false);
        delete plot.status.dataset.error;
        try {
            const packet = nativeMap ?? await scienceArrays.read(endpoint, {
                kind: "native-map", circular: true, datasetId: state.dataset.dataset_id, revision: state.dataset.revision,
                observationIds: state.observationIds,
            }, AbortSignal.any([signal, request.signal]));
            if (signal.aborted || request.signal.aborted) return;
            nativeMap = packet;
            // Read the latest choice after the shared download completes.
            const {polarization} = state;
            const data = {...packet, polarization, amplitude: packet.samples.values(polarization),
                color_rms: packet.color_rms[polarization]};
            const chart = plot.chart ??= new DynamicSpectrum(plot.node, {
                amplitudeLabel,
                context: openMenu,
                click: ({column, channel}) => {
                    if (plot.data.polarization !== state.polarization) return;
                    plot.node.focus({preventScroll: true});
                    for (const key of ["spectrum", "light"]) plots[key].refit = true;
                    selectObservation(plot.data.observation_ids[column]);
                    selectChannel(channel, chart.rows[column].centers);
                    for (const key of ["spectrum", "light"]) {
                        const plot = plots[key];
                        const current = key === "spectrum" ? plot.data?.observation.id === state.id :
                            plot.data?.requested_velocity === state.velocity;
                        if (plot.ready && current) drawPreview(key);
                    }
                },
                change: (frame, axes) => {
                    if (axes.includes("x")) linkRange(frame.manual.x ? frame.range.x : null, "epochRange", "light");
                    if (axes.includes("y")) linkRange(frame.manual.y ? frame.range.y : null, "velocityRange", "spectrum");
                    fitLinkedPreviews(axes.map(axis => axis === "x" ? "light" : "spectrum"));
                    scheduleColorUpdate();
                },
                error: error => failPlot("dynamic", error),
            });
            plot.node.scientificPlot = chart;
            const initial = !plot.data;
            plot.data = data;
            if (initial) {
                chart.setData(data, {x: canvasCalendarTime, y: canvasVelocity});
                chart.setGapMask(maskGaps.checked);
                chart.frame.limits = chart.frame.defaults;
                if (previous?.range) {
                    chart.frame.setMode(previous.mode);
                    chart.frame.setRange(previous.range);
                    state.epochRange = chart.frame.range.x;
                    state.velocityRange = chart.frame.range.y;
                    previous.range = null;
                }
                fitLinkedPreviews();
                for (const key of ["spectrum", "light"]) {
                    if (plots[key].ready && previous?.previews[key]) {
                        plots[key].chart.frame.setRange(previous.previews[key]);
                    }
                }
            } else {
                chart.setPolarization(data);
            }
            chart.normalize(colorPalette.value, logColors.checked);
            plot.node.hidden = false;
            chart.frame.draw();
            plot.ready = true;
            reset.disabled = false;
            plot.status.textContent = data.warnings.join(" ");
            setPlotControls("dynamic", true);
            rotation.ready();
            showScientificRange();
            if (state.velocity !== null) resolveSelection();
            updateMarkers();
        } catch (error) {
            if (!request.signal.aborted && !signal.aborted) failPlot("dynamic", error);
        } finally {
            plot.loading = false;
        }
    }

    const nativeDialog = byId("native-dialog");
    const nativeForm = byId("native-form");
    let nativeTarget;
    function previewNativeExport() {
        const mode = nativeForm.elements.mode.value;
        const {x, y} = mode === "range" && state.selectionBounds ? state.selectionBounds : fullSelectionBounds();
        const [first, last] = x.map(index => state.dataset.observations[index]);
        const velocities = mode === "full" ? "All native channels" : "Inclusive channel centers";
        byId("native-range").textContent = `Epochs ${x[0] + 1}–${x[1] + 1} · ${first.utc} to ${last.utc} UTC\n` +
            `${velocities} · ${y[0]} to ${y[1]} km/s`;
        nativeTarget = new URL(url + "/native-table", location.href);
        nativeTarget.search = new URLSearchParams(mode === "full" ? {mode} :
            {mode, first: first.id, last: last.id, velocity_min: y[0], velocity_max: y[1]});
        byId("native-error").textContent = "";
    }
    on(byId("native-export"), "click", () => {
        nativeForm.elements.mode.value = state.selectionBounds ? "range" : "full";
        previewNativeExport();
        nativeDialog.showModal();
    });
    on(nativeForm, "change", previewNativeExport);
    on(byId("native-cancel"), "click", () => nativeDialog.close());
    on(nativeForm, "submit", async event => {
        event.preventDefault();
        const target = nativeTarget;
        const submit = nativeForm.querySelector("[type=submit]");
        submit.disabled = true;
        try {
            // Validate before handing the stream to the browser's download manager.
            const response = await fetch(target, {method: "HEAD", signal});
            if (!nativeDialog.open || nativeTarget !== target) return;
            if (!response.ok) throw new Error(response.status === 404 ?
                "This selection is stale. Reload the dataset." : `Export unavailable (HTTP ${response.status}).`);
            const link = document.createElement("a");
            link.href = target;
            link.download = "";
            link.click();
            nativeDialog.close();
        } catch (error) {
            if (!signal.aborted) byId("native-error").textContent = failureText(error);
        } finally {
            submit.disabled = false;
        }
    });

    function fullSelectionBounds() {
        const {rows} = plots.dynamic.chart;
        let lower = Infinity, upper = -Infinity;
        for (const {centers} of rows) {
            lower = Math.min(lower, centers[0]);
            upper = Math.max(upper, centers.at(-1));
        }
        return {x: [0, rows.length - 1], y: [lower, upper]};
    }

    function referenceChannels(epoch) {
        const axis = plots.dynamic.chart.rows[epoch];
        const bounds = state.selectionBounds?.y;
        return bounds ? bounds.map(v => plotGeometry.bin(axis.edges, v) + 1) : [1, axis.centers.length];
    }

    function showScientificRange() {
        const {x, y} = state.selectionBounds ?? fullSelectionBounds();
        const channels = referenceChannels(x[0]);
        const reference = channels.includes(0) ? "outside coverage" : `ch ${channels.join("–")} inclusive`;
        byId("scientific-range").textContent = `Epochs ${x[0] + 1}–${x[1] + 1} · Ref E${x[0] + 1} ${reference} · ` +
            `${y[0].toFixed(4)} to ${y[1].toFixed(4)} km/s`;
    }

    function selectedEpochRange(start, end) {
        if (start === undefined) [start, end] = state.selectionBounds?.x ?? [0, state.observationIds.length - 1];
        const endpoint = {first: state.observationIds[start], last: state.observationIds[end]};
        return {endpoint, firstEpoch: start + 1, lastEpoch: end + 1, observationIds: state.observationIds.slice(start, end + 1)};
    }

    on(byId("average-epochs"), "click", async () => {
        const {endpoint, ...epochs} = selectedEpochRange();
        const target = new URL(state.dataset.average_url, location.href);
        const polarization = state.polarization;
        target.search = new URLSearchParams({...endpoint, result_pol: polarization});
        const workspace = workspaces.spectrum;
        const controller = new AbortController();
        const requestSignal = AbortSignal.any([signal, controller.signal]);
        workspace.requests.add(controller);
        const label = `Epochs ${epochs.firstEpoch}–${epochs.lastEpoch}`;
        actionStatus.textContent = `Averaging ${label.toLowerCase()}…`;
        try {
            const data = await scienceArrays.read(target, {
                kind: "average", resultPol: polarization, datasetId: state.dataset.dataset_id, revision: state.dataset.revision, ...epochs,
            }, requestSignal);
            if (requestSignal.aborted) return;
            collectCurve(workspace, data, polarization, `Mean · ${label} · ${polarization}`, "epoch_average");
            selectView(byId("tab-spectrum"));
            actionStatus.textContent = data.warnings.join(" ");
        } catch (error) {
            if (!requestSignal.aborted) actionStatus.textContent = failureText(error);
        } finally {
            workspace.requests.delete(controller);
        }
    });

    function plotSelection(axis) {
        const {chart} = plots.dynamic;
        if (!chart) return null;
        const count = axis === "x" ? state.observationIds.length :
            (plots.spectrum.data?.observation.id === state.id ? plots.spectrum.data.velocity.length :
                chart.rows[activeIndex()].centers.length);
        return {indices: [0, count - 1], range: chart.frame.defaults[axis]};
    }

    function fitLinkedPreviews(keys = ["spectrum", "light"]) {
        for (const key of keys) {
            const plot = plots[key];
            plot.refit = true;
            if (plot.ready) drawPreview(key);
        }
    }

    function applySelectionBounds(axis, side, index) {
        const {chart} = plots.dynamic;
        const range = [...chart.frame.range[axis]];
        if (axis === "x") {
            const time = chart.x[index];
            const epoch = plotGeometry.boundary(chart.time.centers, time);
            range[side] = chart.xEdges[epoch + side];
        } else {
            const {edges} = chart.rows[activeIndex()];
            range[side] = edges[state.channel + side];
        }
        // The camera may be disjoint from the analysis interval. If the new
        // edge crosses its opposite edge, use the full extent on that side.
        if (range[0] >= range[1]) range[1 - side] = chart.frame.defaults[axis][1 - side];
        const unchanged = range.every((value, i) => value === chart.frame.range[axis][i]);
        chart.frame.setRange({[axis]: range}, true);
        // Even an unchanged camera boundary is an explicit fit action.
        if (unchanged) fitLinkedPreviews([axis === "x" ? "light" : "spectrum"]);
        showScientificRange();
    }

    function moveSelection(epochs, channels) {
        const matrix = plots.dynamic.data;
        const limits = state.selectionBounds ?? fullSelectionBounds();
        const step = (index, direction, [first, last]) => {
            const next = index + direction;
            if (next < first || next > last) return direction > 0 ? first : last;
            return next;
        };
        if (epochs) {
            const column = step(matrix.observation_ids.indexOf(state.id), epochs, limits.x);
            selectObservation(matrix.observation_ids[column]);
        }
        if (channels) {
            const {centers} = plots.dynamic.chart.rows[activeIndex()];
            const first = plotGeometry.boundary(centers, limits.y[0]);
            const last = plotGeometry.boundary(centers, limits.y[1], true) - 1;
            if (first <= last) selectChannel(step(state.channel ?? (channels > 0 ? first - 1 : last + 1),
                channels, [first, last]), centers);
        }
    }

    rangeMenu.querySelectorAll("[data-bound]").forEach(button => on(button, "click", () => {
        const limits = state.selectionBounds ?? fullSelectionBounds();
        const [axis, side] = {
            "first-epoch": ["x", 0], "last-epoch": ["x", 1],
            "lower-velocity": ["y", 0], "upper-velocity": ["y", 1],
        }[button.dataset.bound];
        const index = axis === "x" ? activeIndex() : state.channel;
        if (!Number.isInteger(index) || index < 0) return;
        const value = axis === "x" ? index : plots.dynamic.chart.rows[activeIndex()].centers[index];
        // Keep the previous valid scientific interval when an endpoint
        // would invert it, but still honor the requested camera boundary.
        if (side === 0 ? value <= limits[axis][1] : value >= limits[axis][0]) {
            limits[axis][side] = value;
            state.selectionBounds = limits;
        }
        if (rangeMenu.open) rangeSummary.focus();
        rangeMenu.open = false;
        applySelectionBounds(axis, side, index);
    }));

    on(byId("reset-range"), "click", () => {
        state.selectionBounds = null;
        if (rangeMenu.open) rangeSummary.focus();
        rangeMenu.open = false;
        showScientificRange();
    });

    setPlotControls("dynamic", false);

    function linkRange(bounds, key, target) {
        state[key] = bounds;
        const linked = plots[target];
        if (linked.ready && !linked.node.hidden) {
            linked.chart.frame.setRange({x: bounds});
        }
    }

    if (previous) {
        for (const key of Object.keys(workspaces)) renderWorkspace(key);
        for (const key of Object.keys(plots)) setPlotControls(key, false);
        reset.disabled = true;
        byId("mixed-rest").hidden = true;
        byId("dataset-status").textContent = "Updating observations…";
    }
    try {
        state.dataset = await readJSON(url, signal);
        if (signal.aborted) return;
        const {observations} = state.dataset;
        state.observationIds = observations.map(item => item.id);
        state.times = observations.map(item => item.mjd);
        const options = document.createDocumentFragment();
        observations.forEach((item, index) => {
            state.observations.set(item.id, {...item, ordinal: index + 1});
            options.append(new Option(`${index + 1}. ${item.filename} · ${item.utc.replace("T", " ")} UTC`, item.id));
        });
        observationOptions.append(options);
        chooseObservation.disabled = false;
        const sources = [...new Set(observations.map(item => item.source))];
        const source = state.dataset.archive_source ||
            (sources.length === 1 ? sources[0] : `${sources.length} FITS source labels`);
        const summary = byId("dataset-status");
        const start = observations[0].utc.slice(0, 10);
        const end = observations.at(-1).utc.slice(0, 10);
        summary.textContent = `${observations.length} observation${observations.length === 1 ? "" : "s"}`;
        byId("observation-series").textContent = `${source} · ${start === end ? start : `${start} – ${end}`}` +
            ` · Amplitude units: ${state.dataset.unit_distribution}`;
        const notice = byId("mixed-rest");
        const line = observations[0].identified_transition;
        const frequencies = new Set(observations.map(item => item.rest_frequency_hz));
        if (frequencies.size > 1 && line && observations.every(item => item.identified_transition === line)) {
            let low = Infinity, high = 0;
            for (const hz of frequencies) {
                low = Math.min(low, hz);
                high = Math.max(high, hz);
            }
            const delta = high - low;
            const scale = 299792458 * delta / high;
            notice.textContent = `${line} · ${frequencies.size} REST values · Δ${Number(delta.toPrecision(8))} Hz` +
                ` (~${scale.toFixed(2)} m/s equivalent) · Native grids preserved`;
            notice.hidden = false;
        } else {
            notice.hidden = true;
        }
        state.polarization = byId("polarization").value;
        on(byId("polarization"), "change", event => {
            state.polarization = event.target.value;
            rotation.render();
            recolorPreviews();
            loadMatrix();
        });
        let selected = previous?.id;
        if (previous && !state.observations.has(selected)) {
            const position = previous.ids.indexOf(selected);
            const remains = id => state.observations.has(id);
            selected = previous.ids.slice(position + 1).find(remains) ??
                previous.ids.slice(0, position).reverse().find(remains);
        }
        if (previous) previous.ids = null;
        selectObservation(selected ?? observations[0].id);
        if (state.velocity !== null) refresh("light", curveEndpoint(state.velocity), state.velocity, showChannel);
        openVelocityAverage.disabled = false;
        if (panels.dataset.view === "diagnostics") loadDiagnostics();
        loadMatrix();
    } catch (error) {
        if (signal.aborted) return;
        byId("dataset-status").textContent = failureText(error);
        for (const plot of Object.values(plots)) plot.status.textContent = "";
    }
}
