"use strict";

// Only display text is rounded. Native MJDs remain the source of selection and metadata.
function curveDates(first, last, detailed = false) {
    if (detailed) return `MJD ${first}–${last}`;
    for (let digits = 5; digits <= 100; digits++) {
        const a = first.toFixed(digits), b = last.toFixed(digits);
        if (first === last || a !== b) return `MJD ${a}–${b}`;
    }
    return curveDates(first, last, true);
}

// Inclusive indices in the revision, including every row represented by a time cell.
function curveSpan(times, mode, start, end, chart) {
    if (mode === "full") return [0, times.length - 1];
    if (mode === "viewport") {
        if (!chart?.time) throw new Error("Open Dynamic Spectrum to select a viewport.");
        const {lower, upper, representatives} = chart.time;
        const [left, right] = chart.frame.range.x;
        const first = plotGeometry.boundary(upper, left, true);
        const stop = plotGeometry.boundary(lower, right);
        if (first >= stop || right <= left) throw new Error("No observations in this viewport. Pan or choose another range.");
        return [representatives[first], (representatives[stop] ?? times.length) - 1];
    }
    if (mode !== "custom" || !Number.isFinite(start) || !Number.isFinite(end))
        throw new Error("Enter two finite MJD UTC values.");
    if (start > end) throw new Error("Start MJD must be at or before end MJD.");
    const first = plotGeometry.boundary(times, start);
    const stop = plotGeometry.boundary(times, end, true);
    if (first >= stop) throw new Error("No observations in this range. Adjust the dates.");
    return [first, stop - 1];
}

function bindCurveTime(form, getTimes, getChart, signal) {
    const field = form.querySelector(".curve-time");
    const {timeMode, startMjd, endMjd} = form.elements;
    const summary = field.querySelector("output");
    const actions = form.querySelectorAll("[type=submit], [data-export]");
    function read() {
        const custom = timeMode.value === "custom";
        startMjd.disabled = endMjd.disabled = !custom;
        startMjd.parentElement.hidden = endMjd.parentElement.hidden = !custom;
        const times = getTimes();
        let span;
        try {
            // Firefox valueAsNumber rounds some native MJD strings inward at the boundary.
            span = curveSpan(times, timeMode.value, Number(startMjd.value || NaN), Number(endMjd.value || NaN), getChart());
        } catch (error) {
            summary.textContent = error.message;
            summary.title = "";
            for (const action of actions) action.disabled = true;
            return null;
        }
        const [first, last] = span;
        const count = ` · ${last - first + 1} obs.`;
        summary.textContent = curveDates(times[first], times[last]) + count;
        summary.title = curveDates(times[first], times[last], true) + count;
        for (const action of actions) action.disabled = false;
        return span;
    }
    field.addEventListener("input", read, {signal});
    field.addEventListener("change", read, {signal});
    function reset(enabled = true) {
        field.hidden = field.disabled = !enabled;
        timeMode.value = "full";
        startMjd.value = getTimes()[0];
        endMjd.value = getTimes().at(-1);
        read();
    }
    return {read, reset, field};
}
