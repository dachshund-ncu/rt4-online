"use strict";

// Capture the operator's targets at click time, then serialize revisions.
// A late reply can never edit a newly selected epoch or a replacement dataset.
function bindRotation(state, on, signal, apply) {
    const control = key => document.getElementById("rotate-" + key);
    const panel = document.getElementById("rotation");
    const viewer = document.getElementById("viewer");
    const first = control("first"), last = control("last"), range = control("range");
    const status = control("result");
    const together = control("both");
    const step = control("step");
    const toggle = control("toggle");
    const polarization = () => together.checked ? "both" : state.polarization;
    let queue = Promise.resolve(), pending = 0;
    range.checked = false;
    status.textContent = "";
    toggle.disabled = true;
    on(toggle, "click", () => {
        panel.hidden = !panel.hidden;
        toggle.setAttribute("aria-expanded", String(!panel.hidden));
    });

    function render() {
        if (!state.id || signal.aborted) return;
        const active = state.observations.get(state.id).ordinal;
        first.max = last.max = state.observationIds.length;
        first.disabled = last.disabled = !range.checked;
        if (!range.checked) first.value = last.value = active;
        const {dirty, independent, saved, undo} = state.dataset.rotation;
        const included = i => first.valueAsNumber <= i + 1 && i + 1 <= last.valueAsNumber;
        const count = dirty.filter(included).length;
        const blocked = independent.some(included);
        const pol = together.checked ? "LHC + RHC" : state.polarization;
        control("summary").textContent = "Active " + active + " · Epochs " + first.value + "–" + last.value +
            " · " + pol + " · ±" + step.value + " ch · " + count + " edited here" +
            (blocked ? " · Independent I/V · Recalculate before writing FITS" : "") +
            (pending ? " · Pending " + pending : " · Archive writes disabled");
        document.getElementById("rotation-count").textContent = dirty.length ? dirty.length + " unsaved" : "";
        control("undo").disabled = pending || !undo;
        control("restore").disabled = pending || !count;
        control("recalculate").disabled = pending || !blocked;
        control("save").disabled = pending || !count || blocked;
        control("export").disabled = pending || blocked || !(count || saved.some(included));
    }

    async function send(body, label) {
        if (signal.aborted) return;
        const response = await fetch(viewer.dataset.datasetUrl + "/rotation", {
            method: "POST", signal, body: JSON.stringify(body),
            headers: {"Content-Type": "application/json",
                "X-CSRF-Token": document.querySelector("#archive-flags [name=csrf]").value},
        });
        if (!response.ok) {
            const error = await response.json();
            throw new Error(error.error?.message ?? error.message ?? "Edit rejected. Reload to check the revision.");
        }
        if (body.action === "export") {
            const blob = await response.blob();
            const link = document.createElement("a");
            link.href = URL.createObjectURL(blob);
            link.download = blob.type.includes("zip") ? "rotated.zip" : "rotated.fits";
            link.click();
            setTimeout(() => URL.revokeObjectURL(link.href), 60000);
            status.textContent = "Copy downloaded. Session unchanged.";
        } else {
            const result = await response.json();
            if (signal.aborted) return;
            if (result.patches.length) apply(result);
            status.textContent = result.patches.length ? label + " · " + result.patches.length +
                " changed · Collected analyses cleared" : "No change";
        }
    }

    function submit(action, sign) {
        const body = {action};
        let label = action === "rotate" ? (sign > 0 ? "Rotate +" : "Rotate −") : control(action).textContent;
        if (action !== "undo") {
            const a = first.valueAsNumber, b = last.valueAsNumber;
            if (!first.value || !last.value || !first.checkValidity() || !last.checkValidity() || a > b)
                return status.textContent = "Choose an ordered range of epoch numbers.";
            body.first = state.observationIds[a - 1];
            body.last = state.observationIds[b - 1];
            if (action === "rotate") {
                if (!Number.isSafeInteger(step.valueAsNumber) || step.valueAsNumber < 0)
                    return status.textContent = "Use a whole, nonnegative channel count.";
                body.channels = sign * step.valueAsNumber;
                body.pol = polarization();
                label += step.value + " ch · " + (body.pol === "both" ? "LHC + RHC" : body.pol);
            }
            label += " · Epochs " + a + "–" + b;
            if (action === "save") {
                const count = state.dataset.rotation.dirty.filter(i => a <= i + 1 && i + 1 <= b).length;
                if (!confirm("Save " + count + " edited FITS in epochs " + a + "–" + b +
                    "? This masks edges and resets undo for these spectra. Download copies before closing the session.")) return;
                body.confirm = true;
            }
        }
        pending++;
        render();
        queue = queue.then(() => send(body, label)).catch(error => {
            if (!signal.aborted) status.textContent = error.message;
        }).finally(() => { pending--; render(); });
    }

    on(panel, "input", render);
    on(control("plus"), "click", () => submit("rotate", 1));
    on(control("minus"), "click", () => submit("rotate", -1));
    for (const action of ["undo", "restore", "recalculate", "save", "export"])
        on(control(action), "click", () => submit(action));
    return {render, ready() { toggle.disabled = false; render(); }};
}
