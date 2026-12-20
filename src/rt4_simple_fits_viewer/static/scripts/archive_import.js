"use strict";

(() => {
    const get = name => document.getElementById("import-" + name);
    const dialog = document.getElementById("archive-import");
    const {url, csrf} = dialog.dataset;
    const body = dialog.querySelector("tbody");
    const picker = get("picker");
    const filter = get("filter");
    const detail = get("detail");
    const confirmation = get("confirm");
    const message = get("message");
    const error = get("error");
    const limit = Number(dialog.dataset.limit);
    const pageSize = 50;
    const groupSize = 50;
    const bytes = size => size.toLocaleString("en-US") + " B";
    let batch, revision, rows, selected, busy, transfers, pending, page;

    function summary() {
        const ready = rows.filter(r => r.status === "Ready").length;
        const duplicates = rows.filter(r => r.status === "Duplicate").length;
        get("count").textContent = rows.length + " files · " + ready + " ready · " +
            duplicates + " duplicates · " + (rows.length - ready - duplicates) + " other";
        get("transfer").textContent = rows.length ? bytes(rows.reduce((n, r) => n + (r.size_bytes || 0), 0)) +
            " transferred · " + rows.filter(r => r.id).length + " validated" : "";
    }

    async function request(path, method = "GET", data) {
        const headers = {"X-CSRF-Token": csrf};
        if (data) headers["Content-Type"] = "application/json";
        const response = await fetch(url + path, {method, headers, body: JSON.stringify(data)});
        if (response.status === 204) return;
        const result = await response.json();
        if (!response.ok && !result.committed) throw new Error(result.error || "Request failed. Refresh review.");
        return result;
    }

    function controls() {
        const ready = rows.filter(r => r.status === "Ready").length;
        get("selected").textContent = selected.size + " selected";

        get("all").disabled = get("select").disabled = busy || !revision || !ready;
        get("chosen").disabled = get("clear").disabled = busy || !revision || !selected.size;
        get("refresh").disabled = busy || !batch;
        picker.disabled = busy || !batch;
        body.inert = get("pages").inert = busy;
    }

    function button(text, action) {
        const node = document.createElement("button");
        node.className = "control";
        node.textContent = text;
        node.onclick = action;
        return node;
    }

    async function inspect(row) {
        detail.querySelector("h2").textContent = row.path + " · " + row.status;
        detail.querySelector("p").textContent = row.reasons.join(" ");
        const {id, reasons, status, ...metadata} = row;
        const pre = detail.querySelector("pre");
        pre.textContent = JSON.stringify(metadata, null, 2);
        detail.dataset.key = id || "";
        detail.showModal();
        if (!id) return;
        try {
            const cards = await request(batch + "/files/" + id);
            if (detail.dataset.key === id) pre.textContent = JSON.stringify({...metadata, ...cards}, null, 2);
        } catch (e) {
            if (detail.dataset.key === id) pre.textContent = e.message;
        }
    }

    function draw() {
        const prior = filter.value;
        const counts = new Map();
        for (const row of rows) counts.set(row.status, (counts.get(row.status) || 0) + 1);
        filter.replaceChildren(new Option("All (" + rows.length + ")", ""));
        for (const [status, count] of counts) filter.add(new Option(status + " (" + count + ")", status));
        if (counts.has(prior)) filter.value = prior;
        const visible = filter.value ? rows.filter(row => row.status === filter.value) : rows;
        const pages = Math.ceil(visible.length / pageSize);
        page = Math.max(0, Math.min(page, pages - 1));
        get("pages").hidden = pages <= 1;
        get("prev").disabled = page === 0;
        get("next").disabled = page + 1 >= pages;
        get("page").textContent = "Page " + (page + 1) + " of " + pages;
        body.replaceChildren();
        for (const row of visible.slice(page * pageSize, (page + 1) * pageSize)) {
            const tr = body.insertRow();
            const check = document.createElement("input");
            check.type = "checkbox";
            check.setAttribute("aria-label", "Include " + row.path);
            check.disabled = row.status !== "Ready";
            check.checked = selected.has(row.id);
            check.onchange = () => {
                if (check.checked) selected.add(row.id);
                else selected.delete(row.id);
                controls();
            };
            tr.insertCell().append(check);
            const header = row.header || {};
            for (const value of [row.path, header.OBJECT, header["DATE-OBS"], header.MOLECULE, row.destination]) {
                tr.insertCell().textContent = value || "—";
            }
            const status = tr.insertCell();
            status.textContent = status.dataset.status = row.status;
            status.title = row.reasons.join(" ");
            const actions = tr.insertCell();
            actions.append(button("Inspect", () => inspect(row)), button("Remove", () => remove(row)));
        }
        get("empty").hidden = !!rows.length;
        get("progress").max = rows.length || 1;
        get("progress").value = rows.length;
        summary();
        controls();
    }

    async function review() {
        const current = batch;
        busy = true;
        revision = null;
        controls();
        message.textContent = "Checking destinations, duplicate observations and flags…";
        try {
            const result = await request(current);
            if (current !== batch) return;
            rows = [...result.rows, ...rows.filter(r => !r.id)];
            if (rows.some(row => !row.id)) {
                error.textContent = "Some uploads failed. Inspect those rows, remove them and add the files again.";
            }
            revision = result.revision;
            selected = new Set(rows.filter(r => r.status === "Ready" && selected.has(r.id)).map(r => r.id));
            message.textContent = rows.length ? "Inspect a file for metadata and matching evidence." : "";
        } catch (e) {
            if (current !== batch) return;
            error.textContent = e.message;
            message.textContent = "Refresh review before importing.";
        } finally {
            if (current === batch) {
                busy = false;
                draw();
            }
        }
    }

    async function remove(row) {
        busy = true;
        controls();
        error.textContent = "";
        try {
            if (row.id) await request(batch + "/files/" + row.id, "DELETE");
            if (batch) {
                rows = rows.filter(r => r !== row);
                await review();
            }
        } catch (e) {
            error.textContent = e.message;
            busy = false;
            controls();
        }
    }

    function upload(file, cell, progress) {
        return new Promise(resolve => {
            const xhr = new XMLHttpRequest();
            transfers.add(xhr);
            xhr.open("POST", url + batch + "/files");
            xhr.setRequestHeader("Content-Type", "application/octet-stream");
            xhr.setRequestHeader("X-FITS-Name", encodeURIComponent(file.name));
            xhr.setRequestHeader("X-CSRF-Token", csrf);
            xhr.responseType = "json";
            cell.textContent = "Uploading…";
            let sent = 0;
            xhr.upload.onprogress = event => {
                progress.sent += event.loaded - sent;
                sent = event.loaded;
                progress.draw();
            };
            xhr.upload.onload = () => {
                progress.sent += file.size - sent;
                sent = file.size;
                progress.transferred++;
                cell.textContent = "Validating…";
                progress.draw();
            };
            xhr.onloadend = () => {
                transfers.delete(xhr);
                const result = xhr.response;
                if (result?.id) {
                    progress.validated++;
                    cell.textContent = result.valid ? "Validated" : "Check required";
                } else if (xhr.status || batch) {
                    cell.textContent = "Upload failed";
                    rows.push({path: file.name, status: "Upload failed", size_bytes: sent,
                        reasons: [result?.error || "Transfer interrupted. Check the connection and add this file again."]});
                }
                resolve();
            };
            xhr.send(file);
        });
    }

    async function add(files) {
        if (!batch || !files.length) return;
        if (busy) {
            error.textContent = "Wait for the current operation to finish, then add these files again.";
            return;
        }
        const existing = rows.reduce((n, r) => n + (r.size_bytes || 0), 0);
        const totalBytes = existing + files.reduce((n, file) => n + file.size, 0);
        const total = files.length + rows.length;
        if (total > limit || totalBytes > 256 * 1048576 || files.some(file => !file.size || file.size > 4194304)) {
            error.textContent = "Choose up to " + limit +
                " nonempty files, at most 4 MiB each and 256 MiB in total. No files were added.";
            return;
        }
        error.textContent = "";
        busy = true;
        controls();
        filter.value = "";
        filter.disabled = true;
        get("empty").hidden = get("pages").hidden = true;
        get("progress").max = total;
        const current = batch;
        const progress = {
            done: rows.length, sent: existing, transferred: rows.filter(r => r.id).length,
            validated: rows.filter(r => r.id).length, duplicates: rows.filter(r => r.status === "Duplicate").length,
            draw() {
                if (this.frame) return;
                this.frame = requestAnimationFrame(() => this.render());
            },
            render() {
                this.frame = null;
                if (current !== batch) return;
                get("progress").value = this.done;
                get("count").textContent = this.done + " / " + total + " completed · " +
                    this.duplicates + " duplicates";
                get("transfer").textContent = bytes(this.sent) + " / " + bytes(totalBytes) +
                    " transferred · " + this.transferred + " uploaded · " + this.validated + " / " +
                    total + " validated";
            },
        };
        progress.draw();
        message.textContent = "Uploading and validating in private staging…";
        // Keep only the active group in the DOM. All groups share one review and confirmation.
        for (let start = 0; start < files.length && current === batch; start += groupSize) {
            body.replaceChildren();
            get("list").scrollTop = 0;
            const group = files.slice(start, start + groupSize).map(file => {
                const tr = body.insertRow();
                const label = tr.insertCell();
                label.colSpan = 6;
                label.textContent = file.name;
                const cell = tr.insertCell();
                cell.textContent = "Queued";
                return {file, cell};
            });
            let next = 0;
            async function worker() {
                while (current === batch && next < group.length) {
                    const {file, cell} = group[next++];
                    await upload(file, cell, progress);
                    progress.done++;
                    progress.draw();
                }
            }
            await Promise.all([worker(), worker()]);
            if (current === batch && start + groupSize < files.length) {
                try {
                    const preview = await request(current + "/duplicates");
                    progress.duplicates = preview.duplicates;
                    progress.draw();
                } catch (e) {
                    if (current === batch) error.textContent = "Duplicate preview unavailable. " + e.message;
                }
            }
        }
        cancelAnimationFrame(progress.frame);
        if (current !== batch) return;
        progress.render();
        filter.disabled = false;
        page = 0;
        get("list").scrollTop = 0;
        await review();
    }

    function confirm(rowsToAdd) {
        pending = rowsToAdd.map(r => r.id);
        const sources = [...new Set(rowsToAdd.map(r => r.header.OBJECT + " · " + r.destination.split("/")[0]))];
        confirmation.querySelector("p").textContent = "Observations to import: " + pending.length +
            " · Affected sources: " + sources.length;
        confirmation.querySelector("ul").replaceChildren(...sources.map(source => {
            const li = document.createElement("li");
            li.textContent = source;
            return li;
        }));
        confirmation.showModal();
    }

    get("commit").onclick = async () => {
        confirmation.close();
        busy = true;
        controls();
        get("cancel").disabled = true;
        error.textContent = "";
        message.textContent = "Verifying the archive and publishing observations…";
        try {
            const result = await request(batch + "/confirm", "POST", {revision, selected: pending, confirm: "import"});
            batch = null;
            get("work").hidden = true;
            get("cancel").textContent = "Close";
            if (result.error) {
                error.textContent = result.error;
                const filenames = new Map(rows.map(row => [row.id, row.path]));
                message.textContent = ["committed", "failed", "pending"].map(key =>
                    key + " (" + result[key].length + ") " +
                    result[key].map(id => filenames.get(id)).join(", ")).join("\n");
            } else {
                const count = result.committed.length;
                message.textContent = "Imported " + count + (count === 1 ? " observation. " : " observations. ") +
                    "Reopen the dataset to use the updated archive.";
            }
            document.dispatchEvent(new Event("archive-imported"));
        } catch (e) {
            error.textContent = e.message;
            revision = null;
            message.textContent = "Check Archive and refresh the review before retrying.";
        } finally {
            busy = false;
            get("cancel").disabled = false;
            controls();
        }
    };

    async function cancel() {
        if (get("cancel").disabled) return;
        if (!batch) return dialog.close();
        const current = batch;
        batch = null;
        get("cancel").disabled = true;
        for (const xhr of transfers) xhr.abort();
        try {
            await request(current, "DELETE");
            dialog.close();
        } catch (e) {
            error.textContent = e.message + " Unconfirmed files expire automatically.";
            get("cancel").textContent = "Close";
        } finally {
            get("cancel").disabled = false;
        }
    }

    document.addEventListener("click", async event => {
        if (!event.target.closest("#add-observations")) return;
        busy = true;
        batch = revision = null;
        transfers = new Set();
        rows = [];
        page = 0;
        filter.disabled = false;
        selected = new Set();
        get("work").hidden = false;
        get("cancel").textContent = "Cancel";
        get("cancel").disabled = true;
        message.textContent = "Preparing staging…";
        error.textContent = "";
        draw();
        dialog.showModal();
        try {
            batch = "/" + (await request("", "POST")).batch;
            await review();
        } catch (e) {
            message.textContent = "";
            error.textContent = e.message;
        } finally {
            get("cancel").disabled = false;
        }
    });
    picker.onchange = () => { const files = Array.from(picker.files); picker.value = ""; add(files); };
    const drop = get("drop");
    drop.ondragover = event => { event.preventDefault(); drop.dataset.dragging = ""; };
    drop.ondragleave = () => { delete drop.dataset.dragging; };
    drop.ondrop = event => { event.preventDefault(); delete drop.dataset.dragging; add([...event.dataTransfer.files]); };
    function showPage(number) {
        page = number;
        get("list").scrollTop = 0;
        draw();
    }
    filter.onchange = () => showPage(0);
    get("prev").onclick = () => showPage(page - 1);
    get("next").onclick = () => showPage(page + 1);
    get("select").onclick = () => { selected = new Set(rows.filter(r => r.status === "Ready").map(r => r.id)); draw(); };
    get("clear").onclick = () => { selected.clear(); draw(); };
    get("chosen").onclick = () => confirm(rows.filter(r => selected.has(r.id)));
    get("all").onclick = () => confirm(rows.filter(r => r.status === "Ready"));
    get("back").onclick = () => confirmation.close();
    detail.querySelector("button").onclick = () => detail.close();
    get("refresh").onclick = () => { error.textContent = ""; review(); };
    get("cancel").onclick = cancel;
    dialog.oncancel = event => { event.preventDefault(); cancel(); };
})();
