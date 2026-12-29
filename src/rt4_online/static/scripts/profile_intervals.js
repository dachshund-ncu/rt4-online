"use strict";

function prepareProfileInterval(result, data, operation) {
    result.summary = `${result.method} · ${100 * result.level}% · ${result.draws} draws · seed ${result.seed}`;
    const same = (a, b) => a === b || (Number.isNaN(a) && Number.isNaN(b));
    const values = data.profile[operation];
    for (let i = 0; i < values.length; i++) {
        if (!same(data.mjd[i], result.mjd[i]) || !same(values[i], result.value[i])) {
            throw new Error("Interval batch does not match the collected measurements.");
        }
    }
    const ordered = i => Number.isFinite(result.lower[i]) && Number.isFinite(result.upper[i]) &&
        result.lower[i] <= result.upper[i];
    result.measurementOutsideInterval = i => {
        const y = values[i];
        if (operation !== "fwhm" || !result.draws || !Number.isFinite(y) || !ordered(i)) return false;
        // Match Desktop. Compare each endpoint at its own floating-point scale.
        const beyond = (endpoint, gap) => gap > 8 * Number.EPSILON * Math.max(Math.abs(y), Math.abs(endpoint));
        return beyond(result.lower[i], result.lower[i] - y) || beyond(result.upper[i], y - result.upper[i]);
    };
    result.visible = i => Number.isFinite(values[i]) && Number.isFinite(data.mjd[i]) && ordered(i) &&
        ["bounded", "conditional", "truncated"].includes(result.status[i]) && !result.measurementOutsideInterval(i);
    result.tip = i => {
        const span = ordered(i) ? `[${result.lower[i].toPrecision(6)}, ${result.upper[i].toPrecision(6)}] km/s` : "";
        const quality = result.draws ? `detected ${result.detections[i]}/${result.draws} · valid ${result.valid[i]}/${result.draws}` :
            Number.isFinite(result.sigma[i]) ? `σΔ ${result.sigma[i].toPrecision(5)} km/s` : "";
        const retention = Number.isFinite(result.retention[i]) ?
            "retained " + (100 * result.retention[i]).toFixed(1) + "%" : "";
        const warning = result.measurementOutsideInterval(i) ? "Measured FWHM is outside the interval. Bar hidden." : "";
        return [data.observation_ids[i], result.status[i], span, warning, quality, retention, result.reason[i], result.summary].filter(Boolean).join(" · ");
    };
}

function profileIntervalCsv(curve) {
    const a = curve.interval, {data} = curve;
    const headers = ["dataset_id","revision","observation_id","polarization","observable","unit",
        "velocity_min","velocity_max","method","signal","level","condition","draws","seed","requested",
        "noise_estimator","profile_status",...scienceArrays.intervalFields,...scienceArrays.intervalMeta,"measurement_outside_interval"];
    const rows = data.observation_ids.map((id,i) => [data.dataset_id,data.revision,id,curve.polarization,
        curve.operation,"km/s",...data.velocity_bounds,a.method,"observed",a.level,a.condition,a.draws,a.seed,
        a.integration_model,a.noise,data.profile_status[i],...scienceArrays.intervalFields.map(k => a[k][i]),
        ...scienceArrays.intervalMeta.map(k => a[k][i]),a.measurementOutsideInterval(i)]);
    return [headers,...rows].map(row => row.map(v => '"' + String(v).replaceAll('"','""') + '"').join(",")).join("\n");
}

// An interval belongs to one immutable Light Curve snapshot. Only an explicit
// request starts work. The server sees a bounded batch of this polarization.
function bindProfileIntervals(workspace, signal, model, redraw) {
    const get = id => document.getElementById("profile-" + id);
    const dialog = get("intervals"), method = get("method"), draws = get("draws");
    const level = get("level"), seed = get("seed"), status = get("progress");
    const run = get("calculate"), save = get("csv");
    let curve, pending;
    const listen = (element, name, fn) => element.addEventListener(name, fn, {signal});
    function controls() {
        const mc = method.value === "observed_perturbation_v1";
        draws.disabled = seed.disabled = Boolean(pending) || !mc;
        method.disabled = level.disabled = run.disabled = Boolean(pending);
        save.disabled = Boolean(pending) || !curve?.interval;
        get("off").disabled = save.disabled;
    }
    function close() {
        pending?.abort();
        pending = null;
        controls();
        dialog.close();
    }
    listen(get("dismiss"), "click", close);
    listen(dialog, "cancel", close);
    listen(method, "change", controls);
    listen(get("off"), "click", () => {
        delete curve.interval;
        redraw();
        close();
    });
    listen(get("open"), "click", () => {
        curve = workspace.curves.find(c => c.uid === workspace.selectedTrace);
        if (!curve || !Object.hasOwn(scienceArrays.profileLabels, curve.operation)) return;
        const prior = curve.interval;
        method.options[0].disabled = curve.operation !== "velocity_centroid";
        method.value = prior?.method ?? (method.options[0].disabled ? method.options[1].value : method.options[0].value);
        level.value = String(prior?.level ?? 0.6827);
        draws.value = String(prior?.draws || 1000);
        seed.value = String(prior?.seed ?? 69);
        get("target").textContent = curve.name + " · " + model.selectedOptions[0].textContent;
        status.textContent = prior ? prior.summary : "";
        controls();
        dialog.showModal();
    });

    listen(run, "click", async () => {
        if (pending || !dialog.open || !workspace.curves.includes(curve)) return;
        if (!seed.disabled && !seed.reportValidity()) return;
        const active = curve;
        const {data, polarization, operation} = active;
        const [velocityMin, velocityMax] = data.velocity_bounds;
        const n = data.observation_ids.length;
        const params = {interval: operation, profile: polarization, integration_model: model.value,
            level: Number(level.value), method: method.value, seed: seed.disabled ? 0 : Number(seed.value),
            draws: draws.disabled ? 0 : Number(draws.value), velocity_min: velocityMin, velocity_max: velocityMax};
        const key = JSON.stringify(params);
        if (key === active.interval?.key) return close();
        const batch = params.draws ? Math.min(64, Math.floor(32000 / params.draws)) : 512;
        const controller = new AbortController();
        const requestSignal = AbortSignal.any([signal, controller.signal]);
        const current = () => pending === controller && !requestSignal.aborted && dialog.open &&
            curve === active && workspace.curves.includes(active);
        const csrf = document.querySelector('input[name="csrf"]').value;
        const endpoint = new URL(workspace.intervalURL, location.href);
        let job;
        function cancelBatch() {
            if (!job) return;
            fetch(endpoint.href + "/" + job, {
                method: "DELETE", headers: {"X-CSRF-Token": csrf}, keepalive: true,
            }).catch(() => {}); // The connection may already be gone.
        }
        requestSignal.addEventListener("abort", cancelBatch, {once:true});
        pending = controller;
        workspace.requests.add(controller);
        controls();
        try {
            const result = {...params, key};
            for (let first = 0; first < n; first += batch) {
                status.textContent = `Computing ${first} / ${n}…`;
                const ids = data.observation_ids.slice(first, first + batch);
                job = Array.from(crypto.getRandomValues(new Uint8Array(16)),
                    b => b.toString(16).padStart(2, "0")).join("");
                const url = new URL(endpoint);
                url.search = new URLSearchParams({...params, job, first: ids[0], last: ids.at(-1)});
                const response = await scienceArrays.read(url, {
                    kind: "profile-interval", datasetId: data.dataset_id, revision: data.revision,
                    observationIds: ids, params,
                }, requestSignal);
                job = null;
                if (!current()) return;
                for (const field of scienceArrays.intervalFields) {
                    result[field] ??= new Float64Array(n);
                    result[field].set(response[field], first);
                }
                for (const field of scienceArrays.intervalMeta) (result[field] ??= []).push(...response[field]);
                result.condition = response.condition;
                result.noise = response.noise_estimator;
            }
            prepareProfileInterval(result, data, operation);
            active.interval = result;
            redraw();
            status.textContent = result.summary;
        } catch (error) {
            if (current()) status.textContent = error.message;
        } finally {
            requestSignal.removeEventListener("abort", cancelBatch);
            workspace.requests.delete(controller);
            if (pending === controller) {
                pending = null;
                controls();
            }
        }
    });
    listen(save, "click", () => {
        const csv = profileIntervalCsv(curve);
        const link = document.createElement("a");
        link.href = URL.createObjectURL(new Blob([csv + "\n"], {type: "text/csv"}));
        link.download = curve.operation + "_" + curve.polarization + "_intervals.csv";
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    });
    signal.addEventListener("abort", close, {once:true});
    return () => {
        close();
        for (const c of workspace.curves) delete c.interval;
    };
}
