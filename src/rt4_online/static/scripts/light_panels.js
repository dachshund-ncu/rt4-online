"use strict";

// Keys are scientific dimensions plus declared units. Ambiguous selections
// have private axes. Fully undeclared series share an explicitly unknown axis.
function lightPanelGroup({operation, data, uid}) {
    const {unit, status} = data.amplitude_unit ?? {};
    const integral = operation === "velocity_integral";
    const rank = operation === "fwhm" ? 3 : ["velocity_centroid", "peak_velocity"].includes(operation) ? 2 : integral ? 1 : 0;
    const title = ["Flux density", "Integrated flux", "Line position", "Line width"][rank];
    const physical = rank >= 2 ? "km/s" : integral ? data.integrated_unit : unit;
    const label = physical || (status || "undeclared") + (integral ? " units × km/s" : " units");
    const key = JSON.stringify([rank, physical ?? null, rank < 2 && status ? uid : null]);
    return {key, rank, title, unit: label, axis: `${title} (${label})`};
}

function lightExtents({x, y, error, interval}) {
    let first = Infinity, last = -Infinity, low = Infinity, high = -Infinity;
    for (let i = 0; i < x.length; ++i) {
        if (!Number.isFinite(x[i]) || !Number.isFinite(y[i])) continue;
        if (interval?.visible(i)) {
            low = Math.min(low, interval.lower[i]);
            high = Math.max(high, interval.upper[i]);
        }
        const e = Number.isFinite(error?.[i]) && error[i] > 0 ? error[i] : 0;
        first = Math.min(first, x[i]);
        last = Math.max(last, x[i]);
        low = Math.min(low, Math.max(-Number.MAX_VALUE, y[i] - e));
        high = Math.max(high, Math.min(Number.MAX_VALUE, y[i] + e));
    }
    return first <= last ? {x: [first, last], y: [low, high]} : null;
}

function lightNearest(trace, mjd, tolerance) {
    const {x, y} = trace;
    let best = Infinity, index = -1;
    for (let i = plotGeometry.boundary(x, mjd - tolerance); i < x.length && x[i] <= mjd + tolerance; i++) {
        const distance = Math.abs(x[i] - mjd);
        if (Number.isFinite(y[i]) && distance < best) {
            best = distance;
            index = i;
        }
    }
    return index;
}

class LightPanelModel {
    panels = [];
    traces = new Map();
    next = 1;

    create(title = `Panel ${this.next}`) {
        const panel = {id: this.next++, title, ids: [], enabled: true};
        this.panels.push(panel);
        return panel;
    }

    compatible(panel, id) {
        return !panel.ids.length || this.traces.get(panel.ids[0]).group.key === this.traces.get(id).group.key;
    }

    assign() {
        const placed = new Set(this.panels.flatMap(p => p.ids));
        for (const [id, {group}] of this.traces) {
            if (placed.has(id)) continue;
            const dest = this.panels.find(p => p.ids.length && this.compatible(p, id)) ?? this.create(group.title);
            dest.ids.push(id);
        }
    }

    sync(traces) {
        this.traces = traces;
        this.panels = this.panels.filter(p => {
            if (!p.ids.length) return traces.size > 0;
            p.ids = p.ids.filter(id => traces.has(id));
            return p.ids.length;
        });
        if (!this.panels.length) this.automatic();
        else this.assign();
    }

    automatic() {
        this.panels = [];
        this.assign();
        const rank = panel => this.traces.get(panel.ids[0]).group.rank;
        this.panels.sort((a, b) => rank(a) - rank(b));
    }

    remove(index) {
        this.panels.splice(index, 1);
        this.assign();
    }

    move(id, dest) {
        const source = this.panels.find(p => p.ids.includes(id));
        if (!source || source === dest || !this.compatible(dest, id)) return false;
        source.ids.splice(source.ids.indexOf(id), 1);
        dest.ids.push(id);
        return true;
    }

    fit(panels, axis, hidden) {
        let low = Infinity, high = -Infinity;
        for (const panel of panels) {
            if (!panel.enabled) continue;
            for (const id of panel.ids) {
                const extent = this.traces.get(id).bounds?.[axis];
                if (!extent || hidden.has(id)) continue;
                low = Math.min(low, extent[0]);
                high = Math.max(high, extent[1]);
            }
        }
        if (low > high) return null;
        return axis === "x" && low === high ? [low - .5, high + .5] : plotGeometry.expand([low, high]);
    }
}

function bindLightPanels(workspace, signal, calendar, makeTrace, error) {
    const get = id => document.getElementById(id);
    const on = (target, event, fn) => target.addEventListener(event, fn, {signal});
    const layout = get("light-layout"), root = get("light-panels");
    const manage = get("manage-panels"), dialog = get("panel-dialog");
    const choice = get("panel-choice"), curve = get("panel-curve"), destination = get("panel-destination");
    const title = get("panel-title"), enabled = get("show-panel");
    const resetTime = get("reset-panel-time"), save = get("export-figure");
    const model = new LightPanelModel();
    const views = new Map();
    const multi = () => layout.value !== "single";
    const visible = () => model.panels.filter(p => p.enabled);
    const columns = count => layout.value === "side" ? count : layout.value === "grid" ? Math.min(2, count) : 1;
    const connect = workspace.tools.querySelector("[data-connect]");
    const legend = workspace.tools.querySelector("[data-legend]");
    let time = null, cursor = null;
    layout.value = "single";

    function shareTime(range) {
        if (!range) return;
        time = range;
        for (const {chart} of views.values()) {
            const frame = chart.frame;
            if (frame.range.x[0] !== range[0] || frame.range.x[1] !== range[1]) frame.setRange({x: range});
        }
    }

    function resetY(panel) {
        const y = model.fit([panel], "y", workspace.hidden);
        if (y) views.get(panel).chart.frame.setRange({y});
    }

    function reset() {
        shareTime(model.fit(model.panels, "x", workspace.hidden));
        for (const p of visible()) resetY(p);
    }

    function inspect(mjd) {
        cursor = mjd;
        for (const p of visible()) {
            const {chart, output} = views.get(p);
            const {frame} = chart;
            const details = [];
            if (cursor !== null && frame.x) {
                const tolerance = Math.abs(frame.x.fromPixel(8) - frame.x.fromPixel(0));
                for (const t of chart.traces) {
                    if (workspace.hidden.has(t.id)) continue;
                    const i = lightNearest(t, cursor, tolerance);
                    if (i < 0) {
                        details.push(`MJD ${cursor.toFixed(7)} · No nearby measurement · ${numberedCurve(t.id, t.detail ?? t.name)}`);
                        continue;
                    }
                    // Keep all observations at the nearest MJD in the stacked readout.
                    for (let j = i; j < t.x.length && t.x[j] === t.x[i]; j++) {
                        if (!Number.isFinite(t.y[j])) continue;
                        const e = t.error?.[j];
                        const sigma = t.interval ? " · " + t.interval.tip(j) :
                            Number.isFinite(e) && e >= 0 ? ` ± ${e.toPrecision(5)}` : "";
                        details.push(`MJD ${t.x[j]} · ${t.y[j].toPrecision(8)} ${t.group.unit}${sigma} · ${numberedCurve(t.id, t.detail ?? t.name)}`);
                    }
                }
            }
            output.textContent = details.join("   |   ");
            output.title = details.join("\n");
            chart.frame.node.title = output.title;
            frame.schedule(false);
        }
    }

    function createView(panel) {
        const card = document.createElement("section");
        const header = document.createElement("header"), heading = document.createElement("h3");
        const y = document.createElement("button");
        y.className = "control";
        y.textContent = "Reset Y";
        y.type = "button";
        header.append(heading, y);
        const node = document.createElement("div"), output = document.createElement("output");
        node.className = "scientific-plot";
        node.id = `curve-panel-${panel.id}`;
        card.append(header, node, output);
        const chart = node.scientificPlot = new LinePlot(node, {
            error, hidden: workspace.hidden, fitValidPairs: true, middlePan: true,
            ...lightPlotOptions(error, signal),
            resetRanges: () => ({x: model.fit(model.panels, "x", workspace.hidden) ?? time ?? [0, 1],
                y: model.fit([panel], "y", workspace.hidden) ?? chart.frame.range.y}),
            change: (frame, axes) => {
                if (axes.includes("x")) shareTime(frame.range.x);
                if (cursor !== null) inspect(null);
            },
            overlay(frame, ink) {
                if (cursor === null) return;
                const x = frame.x.toPixel(cursor);
                ink.strokeStyle = frame.colors.foreground;
                ink.lineWidth = 1;
                ink.beginPath();
                ink.moveTo(x, frame.rect.top);
                ink.lineTo(x, frame.rect.bottom);
                ink.stroke();
            },
        });
        chart.readout = output;
        chart.frame.options.hover = null; // use the synchronized key instead of covering the plot
        const events = {signal: chart.frame.abort.signal};
        y.addEventListener("click", () => resetY(panel), events);
        node.addEventListener("pointermove", e => {
            const frame = chart.frame, point = frame.point(e);
            inspect(!frame.drag && frame.rect && frame.inside(point) ? frame.x.fromPixel(point.x) : null);
        }, events);
        node.addEventListener("pointerleave", () => inspect(null), events);
        return {card, chart, heading, output};
    }

    function dispose(panel) {
        const {chart, card} = views.get(panel);
        chart.frame.node.scientificPlot = null;
        chart.dispose();
        card.remove();
        views.delete(panel);
    }

    function refresh() {
        for (const [p, view] of views) {
            const {chart, heading} = view;
            const traces = p.ids.map(id => model.traces.get(id));
            for (const t of traces) t.connected = connect.checked;
            heading.textContent = heading.title = p.title;
            chart.panelTitle = p.title;
            chart.selectedTrace = workspace.selectedTrace;
            chart.setTraces(traces, {x: calendar, y: {title: traces[0]?.group.axis ?? ""}}, legend.checked);
            chart.frame.tooltip.hidden = true;
        }
        if (multi()) inspect(null);
    }

    function arrange() {
        const active = multi();
        if (active && !views.size && model.traces.size) model.automatic();
        const shown = visible();
        workspace.node.hidden = active;
        root.hidden = manage.hidden = resetTime.hidden = !active;
        get("light-group-label").hidden = active || get("light-group").options.length < 2;
        save.disabled = !workspace.curves.length || (active && !shown.length);
        manage.disabled = resetTime.disabled = !workspace.curves.length;
        for (const p of views.keys()) if (!model.panels.includes(p)) dispose(p);
        if (!active && !views.size) return;
        const fresh = [];
        for (const p of model.panels) {
            if (!views.has(p)) {
                views.set(p, createView(p));
                fresh.push(p);
            }
            views.get(p).card.hidden = !p.enabled;
        }
        root.style.setProperty("--columns", Math.max(1, columns(shown.length)));
        // Preserve the live canvases and observers when only the column count changes.
        const cards = model.panels.map(p => views.get(p).card);
        if (!shown.length) root.replaceChildren(...cards, "No visible panels. Add curves or open Manage panels.");
        else if (root.childNodes.length !== cards.length || cards.some((card, i) => root.children[i] !== card))
            root.replaceChildren(...cards);
        if (active) arrangeTimeLabels();
        refresh();
        time ??= model.fit(model.panels, "x", workspace.hidden);
        shareTime(time);
        for (const p of fresh) resetY(p);
    }

    function sync() {
        const traces = new Map(), added = new Set();
        for (const c of workspace.curves) {
            let t = model.traces.get(c.uid);
            if (!t || t.interval !== c.interval) {
                if (!t) added.add(c.uid);
                t = makeTrace(c, connect.checked);
                t.interval = c.interval;
                t.group = lightPanelGroup(c);
                t.bounds = lightExtents(t);
                t.valueLabel = t.group.axis;
            }
            traces.set(c.uid, t);
        }
        model.sync(traces);
        if (!traces.size) time = null;
        arrange();
        // Expand only for newly collected, out-of-frame data. Layout changes
        // and visibility toggles leave both cameras untouched.
        for (const p of visible()) {
            const frame = views.get(p)?.chart.frame;
            if (!frame) continue;
            for (const id of p.ids) {
                if (!added.has(id) || workspace.hidden.has(id)) continue;
                const bounds = traces.get(id).bounds;
                if (!bounds) continue;
                const outside = axis => bounds[axis][0] < frame.range[axis][0] || bounds[axis][1] > frame.range[axis][1];
                if (outside("x")) shareTime(model.fit(model.panels, "x", workspace.hidden));
                if (outside("y")) resetY(p);
            }
        }
        if (dialog.open) fillManager(0);
    }

    function destinations() {
        destination.replaceChildren();
        model.panels.forEach((p, i) => {
            if (p.ids.includes(curve.value)) get("panel-split").disabled = p.ids.length < 2;
            else if (model.compatible(p, curve.value)) destination.add(new Option(choice.options[i].text, i));
        });
        get("panel-move").disabled = destination.disabled = !destination.options.length;
    }

    function selectPanel() {
        const index = choice.selectedIndex;
        const panel = model.panels[index];
        title.value = panel.title;
        enabled.checked = panel.enabled;
        get("panel-up").disabled = !index;
        get("panel-down").disabled = index === model.panels.length - 1;
    }

    function fillManager(index) {
        if (!model.panels.length) return dialog.close();
        const current = curve.value;
        choice.replaceChildren(...model.panels.map((p, i) => new Option(`${i + 1}. ${p.title} (${p.ids.length})`, i)));
        choice.selectedIndex = Math.min(index, model.panels.length - 1);
        curve.replaceChildren(...Array.from(model.traces.values(), t => new Option(numberedCurve(t.id, t.name), t.id)));
        if (model.traces.has(current)) curve.value = current;
        selectPanel();
        destinations();
    }

    // When the bottom axis scrolls away, keep MJD on every visible card.
    const resize = new ResizeObserver(() => {
        if (multi()) arrangeTimeLabels();
    });
    function arrangeTimeLabels() {
        const shown = visible(), cols = columns(shown.length);
        const scrolls = root.scrollHeight > root.clientHeight;
        shown.forEach((p, i) => {
            const frame = views.get(p).chart.frame;
            frame.hideTop = i >= cols;
            frame.hideBottom = !scrolls && i + cols < shown.length;
            frame.schedule();
        });
    }
    resize.observe(root);
    on(layout, "change", () => {
        arrange();
        root.scrollTo(0, 0);
    });
    on(resetTime, "click", () => shareTime(model.fit(model.panels, "x", workspace.hidden)));
    on(manage, "click", () => { fillManager(0); dialog.showModal(); });
    on(choice, "change", selectPanel);
    on(curve, "change", destinations);
    on(title, "change", () => {
        const i = choice.selectedIndex;
        if (title.value.trim()) model.panels[i].title = title.value.trim();
        fillManager(i);
        refresh();
    });
    on(enabled, "change", () => {
        model.panels[choice.selectedIndex].enabled = enabled.checked;
        arrange();
    });
    for (const [id, step] of [["panel-up", -1], ["panel-down", 1]]) on(get(id), "click", () => {
        const i = choice.selectedIndex;
        model.panels.splice(i + step, 0, ...model.panels.splice(i, 1));
        arrange();
        fillManager(i + step);
    });
    on(get("panel-new"), "click", () => {
        model.create();
        arrange();
        fillManager(model.panels.length - 1);
        title.select();
    });
    on(get("panel-remove"), "click", () => {
        const index = choice.selectedIndex;
        const returned = model.panels[index].ids;
        model.remove(index);
        arrange();
        for (const p of visible()) if (p.ids.some(id => returned.includes(id))) resetY(p);
        fillManager(index);
    });
    for (const id of ["panel-move", "panel-split"]) on(get(id), "click", () => {
        const from = model.panels.find(p => p.ids.includes(curve.value));
        const dest = id === "panel-move" ? model.panels[Number(destination.value)] : model.create(model.traces.get(curve.value).name);
        model.move(curve.value, dest);
        arrange();
        resetY(from);
        resetY(dest);
        fillManager(model.panels.indexOf(dest));
    });
    on(get("panel-auto"), "click", () => {
        model.automatic();
        arrange();
        reset();
        fillManager(0);
    });
    const formats = get("figure-dialog");
    on(save, "click", () => { formats.returnValue = ""; formats.showModal(); });
    on(formats, "close", async () => {
        if (!["png", "pdf"].includes(formats.returnValue)) return;
        const tiles = multi() ? visible().map(p => views.get(p)) : [{chart: workspace.chart}];
        try {
            await exportLightFigure(tiles, columns(tiles.length), formats.returnValue, get("figure-white").checked, signal);
        } catch (failure) { if (!signal.aborted) error(failure); }
    });
    on(document, "viewer-theme", refresh);
    signal.addEventListener("abort", () => {
        resize.disconnect();
        for (const p of views.keys()) dispose(p);
        dialog.close();
        formats.close();
        root.replaceChildren();
        root.hidden = true;
    }, {once: true});
    return {sync, refresh, multi, reset,
        cancelZoom: () => multi() && visible().some(p => views.get(p)?.chart.frame.cancelZoom())};
}
