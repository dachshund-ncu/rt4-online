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
    const polName = pol => pol === "both" ? "LHC + RHC" : pol;
    const describe = ([k, pol]) => (k > 0 ? "+" : "") + k + " ch · " + polName(pol);

    function undoAllDetails() {
        const {archive_source, rotation} = state.dataset;
        const scope = archive_source ? "for archive source " + archive_source : "in the entire loaded dataset";
        const affected = rotation.count === 1 ? "1 observation" : rotation.count + " observations";
        const collection = archive_source ? " in the loaded collection" : "";
        const question = "Undo all unsaved rotations " + scope + "?\n\nThis will affect " +
            affected + collection + ", including any outside the current view.\n\nSession saves will be preserved.";
        return {question, label: "Rotations undone " + scope + " · " + affected};
    }

    let indexed, dirtySet, savedSet, independentSet;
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
        const {dirty, independent, saved, undo, count} = state.dataset.rotation;
        // Selection changes are frequent. Index once per immutable revision.
        if (indexed !== state.dataset.rotation) {
            indexed = state.dataset.rotation;
            dirtySet = new Set(dirty);
            savedSet = new Set(saved);
            independentSet = new Set(independent);
        }
        const a = first.valueAsNumber, b = last.valueAsNumber;
        const included = i => a <= i + 1 && i + 1 <= b;
        const edited = range.checked ? dirty.filter(included).length : Number(dirtySet.has(active - 1));
        const blocked = range.checked ? independent.some(included) : independentSet.has(active - 1);
        const downloadable = edited || (range.checked ? saved.some(included) : savedSet.has(active - 1));
        const previous = undo[active - 1];
        const target = "Epoch " + active + " · Last " + (previous ? describe(previous) : "none");
        const base = savedSet.has(active - 1) ? "Session save" : "Opened FITS";
        const scope = range.checked ? "Epochs " + first.value + "–" + last.value : "Active epoch";
        control("summary").textContent = target + " · Base " + base +
            (range.checked ? " · " + scope + " · " + edited + " edited" : "") +
            " · Next ±" + step.value + " ch " + polName(polarization()) +
            (blocked ? " · Independent I/V · Recalculate before writing FITS" : "") +
            (pending ? " · Pending " + pending : "");
        document.getElementById("rotation-count").textContent = dirty.length ? dirty.length + " unsaved" : "";
        control("undo").disabled = pending || !previous;
        control("undo").title = target + " · " + state.observations.get(state.id).filename;
        control("undo_all").disabled = pending || !count;
        control("undo_all").title = undoAllDetails().question;
        control("recalculate").disabled = pending || !blocked;
        control("save").disabled = pending || !edited || blocked;
        control("save").title = scope + " · " + edited + " edited FITS · Private session only. Archive writes disabled.";
        control("export").disabled = pending || blocked || !downloadable;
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
            status.textContent = result.patches.length ? label + " · Analyses cleared" : "No change";
        }
    }

    function submit(action, sign) {
        const body = {action};
        let label = action === "rotate" ? (sign > 0 ? "Rotate +" : "Rotate −") : control(action).textContent;
        if (action === "undo") {
            body.observation_id = state.id;
            label += " · Epoch " + state.observations.get(state.id).ordinal;
        } else if (action === "undo_all") {
            const details = undoAllDetails();
            if (!confirm(details.question)) return;
            label = details.label;
            body.confirm = true;
        } else {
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
                label += step.value + " ch · " + polName(body.pol);
            }
            label += a === b ? " · Epoch " + a : " · Epochs " + a + "–" + b;
            if (action === "recalculate" &&
                !confirm("Replace independent I/V in epochs " + a + "–" + b +
                    " with values derived from LHC and RHC? This discards their independent rotations.")) return;
            if (action === "save") {
                const count = state.dataset.rotation.dirty.filter(i => a <= i + 1 && i + 1 <= b).length;
                if (!confirm("Save " + count + " edited FITS in epochs " + a + "–" + b +
                    " in this session only? This masks edges and ends undo for these spectra. The archive stays unchanged. Download copies before closing.")) return;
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
    for (const action of ["undo", "undo_all", "recalculate", "save", "export"])
        on(control(action), "click", () => submit(action));
    return {render, ready() { toggle.disabled = false; render(); }};
}
