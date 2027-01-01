"use strict";

function bindArchiveDownload(page, selection) {
    const trigger = page.querySelector("#download-fits");
    const dialog = page.querySelector("#fits-chooser");
    const find = selector => dialog.querySelector(selector);
    const message = find("[data-message]");
    const save = find("[data-save]");
    const reload = find("[data-reload]");
    const from = find("[data-from]");
    const through = find("[data-through]");
    const limit = 100;
    let rows = [], chosen = new Set(), offset = 0, descending = false, fields, request;

    function summary() {
        let size = 0;
        for (const id of chosen) size += rows[id].size;
        find("output").textContent = chosen.size + " of " + rows.length + " · " +
            (size < 1048576 ? (size / 1024).toFixed(1) + " KiB" : (size / 1048576).toFixed(2) + " MiB");
        save.disabled = !chosen.size;
        save.textContent = chosen.size > 1 ? "Download ZIP" : "Download FITS";
    }

    function render() {
        const body = find("tbody");
        body.replaceChildren();
        const end = Math.min(rows.length, offset + limit);
        for (let i = offset; i < end; i++) {
            const item = rows[descending ? rows.length - 1 - i : i];
            const row = body.insertRow();
            const label = document.createElement("label");
            const box = document.createElement("input");
            box.type = "checkbox";
            box.checked = chosen.has(item.id);
            box.onchange = () => {
                if (box.checked) chosen.add(item.id);
                else chosen.delete(item.id);
                summary();
            };
            label.append(box, " " + (item.id + 1) + " · " + item.utc);
            row.insertCell().append(label);
            row.insertCell().textContent = item.mjd.toFixed(7);
            row.insertCell().textContent = item.filename;
        }
        find(".fits-scroll").scrollTop = 0;
        find("[data-prev]").disabled = !offset;
        find("[data-next]").disabled = end === rows.length;
        find("[data-page]").textContent = rows.length ? (offset + 1) + "–" + end : "";
        find("[data-sort]").textContent = "Date (UTC) " + (descending ? "↓" : "↑");
        summary();
    }

    function select(predicate) {
        chosen = new Set(rows.filter(predicate).map(row => row.id));
        const first = descending ? rows.findLastIndex(predicate) : rows.findIndex(predicate);
        const position = descending ? rows.length - 1 - first : first;
        offset = first < 0 ? 0 : Math.floor(position / limit) * limit;
        render();
    }

    function failed(reason) {
        message.textContent = reason || "Could not download. Refresh the selection and retry.";
        reload.hidden = false;
    }

    async function load() {
        request?.abort();
        const current = request = new AbortController();
        const ids = selection();
        const params = new URLSearchParams({csrf: page.querySelector("#archive-form").elements.csrf.value});
        const headers = {"X-Archive-Catalogue": page.querySelector("#archive-form").dataset.catalogue};
        for (const id of ids) params.append("dataset_id", id);
        rows = [];
        descending = false;
        from.value = through.value = "";
        reload.hidden = true;
        message.textContent = "Loading observations…";
        select(() => false);
        try {
            const response = await fetch(dialog.dataset.list, {method: "POST", body: params, headers, signal: current.signal});
            const data = await response.json();
            if (current !== request || !dialog.open || selection() !== ids) return;
            if (!response.ok) return failed(data.error.message);
            fields = params;
            fields.set("selection", data.selection);
            rows = data.observations;
            message.textContent = "";
            select(() => true);
        } catch {
            if (!current.signal.aborted) failed();
        }
    }

    trigger.onclick = () => { dialog.showModal(); load(); };
    reload.onclick = load;
    find("[data-close]").onclick = () => dialog.close();
    dialog.onclose = () => {
        if (dialog.open) return;
        request?.abort();
        request = null;
    };
    find("[data-all]").onclick = () => select(() => true);
    find("[data-clear]").onclick = () => select(() => false);
    find("[data-range]").onclick = () => select(item => {
        const date = item.utc.slice(0, 10);
        return (!from.value || date >= from.value) && (!through.value || date <= through.value);
    });
    find("[data-prev]").onclick = () => { offset -= limit; render(); };
    find("[data-next]").onclick = () => { offset += limit; render(); };
    find("[data-sort]").onclick = () => { descending = !descending; offset = 0; render(); };

    // Native attachment delivery avoids materializing a second ZIP in browser memory.
    // Only error documents navigate the hidden frame.
    const frame = document.createElement("iframe");
    frame.hidden = true;
    frame.name = "fits-response";
    frame.onload = () => {
        const doc = frame.contentDocument;
        if (doc && doc.URL !== "about:blank") failed(doc.body.textContent);
    };
    dialog.append(frame);
    save.onclick = () => {
        if (selection().join() !== fields.getAll("dataset_id").join()) return failed("Selection changed. Refresh the list.");
        const form = document.createElement("form");
        form.method = "post";
        form.action = dialog.dataset.download;
        form.target = frame.name;
        const params = new URLSearchParams(fields);
        for (const id of chosen) params.append("observation", id);
        for (const [name, value] of params) {
            const input = document.createElement("input");
            Object.assign(input, {type: "hidden", name, value});
            form.append(input);
        }
        message.textContent = "";
        dialog.append(form);
        form.submit();
        form.remove();
    };
    return trigger;
}
