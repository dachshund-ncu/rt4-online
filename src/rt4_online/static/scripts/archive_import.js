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

    const replaceable = row => row.status === "Replacement available";
    let replacing = false, reviewed;

    const flagName = "flagged_obs.dat";
    let groups, approved, pendingSources, flags, pendingFlags;

    function scope(id) {
        const group = groups[id];
        return group && group.name + "/" + group.band;
    }

    function flagSummary(flag, members) {
        const group = groups[flag.group];
        const matched = members.filter(row => flag.matches[row.id]);
        const unmatched = flag.records - matched.reduce((count, row) => count + flag.matches[row.id], 0);
        const active = members.length - matched.length;
        return flag.path + " · " + group.label + " · " + group.name + "/" + group.band +
            " · Records " + flag.records + " · Matched observations " + matched.length +
            " · Unmatched records " + unmatched + " · Active observations " + active +
            (members.length && !active ? ". All excluded. This dataset cannot open until exclusions change." : "");
    }

    function flagReview() {
        const container = get("flags");
        container.hidden = !flags.length;
        container.replaceChildren();
        for (const [index, flag] of flags.entries()) {
            flag.group = flag.proposed || "";
            const section = document.createElement("section");
            const title = document.createElement("strong");
            title.textContent = flag.path + " · List " + (index + 1) +
                (flag.sha256 ? " · SHA-256 " + flag.sha256.slice(0, 12) + "…" : "");
            const tools = document.createElement("div");
            tools.className = "import-tools";
            const select = document.createElement("select");
            select.className = "control";
            select.setAttribute("aria-label", "Destination for list " + (index + 1));
            select.add(new Option("Assign source and band…", ""));
            const hits = new Map();
            for (const row of rows) {
                if (flag.matches?.[row.id]) hits.set(scope(row.group), (hits.get(scope(row.group)) || 0) + 1);
            }
            const listed = new Set();
            for (const group of Object.values(groups)) {
                if (group.blocked || listed.has(scope(group.id))) continue;
                listed.add(scope(group.id));
                select.add(new Option(group.label + " · " + scope(group.id) +
                    " · " + (hits.get(scope(group.id)) || 0) + " matches", group.id));
            }
            select.value = flag.group;
            select.disabled = !!flag.reasons.length || select.length === 1;
            select.onchange = () => { flag.group = select.value; controls(); };
            tools.append(select, button("Remove list", () => remove(flag)));
            const sample = document.createElement("p");
            sample.textContent = flag.sample?.join(" · ") || "";
            flag.summary = document.createElement("p");
            section.append(title, tools, sample, flag.summary);
            container.append(section);
        }
    }

    function flagControls() {
        const assigned = new Set();
        let all = true, chosen = true;
        for (const flag of flags) {
            if (!flag.summary) {
                all = chosen = false;
                continue;
            }
            const group = groups[flag.group];
            let issue = flag.reasons.join(" ");
            if (!issue && !revision) issue = "Check the destinations before assigning this list.";
            if (!issue && (!group || group.blocked)) issue = "Assign this list to a new source or band, or remove it.";
            if (!issue && assigned.has(scope(flag.group))) issue = "Choose a different destination for each list.";
            assigned.add(scope(flag.group));
            if (issue) {
                flag.summary.setAttribute("role", "alert");
                flag.summary.textContent = issue;
                all = chosen = false;
                continue;
            }
            flag.summary.removeAttribute("role");
            const members = rows.filter(row => scope(row.group) === scope(flag.group) &&
                ["New source", "New band"].includes(row.status));
            const included = members.filter(row => selected.has(row.id));
            flag.summary.textContent = (included.length ? "Selected · " : "Proposed · ") +
                flagSummary(flag, included.length ? included : members);
            if (!members.some(row => approved.has(row.group))) all = false;
            if (!included.length) chosen = false;
        }
        return {all, chosen};
    }

    function selectable(row) {
        return row.status === "Ready" ||
            (["New source", "New band"].includes(row.status) && approved.has(row.group));
    }

    function sourceReview() {
        const container = get("groups");
        container.replaceChildren();
        get("sources").hidden = !Object.keys(groups).length;
        for (const group of Object.values(groups)) {
            const section = document.createElement("section");
            const heading = document.createElement("strong");
            heading.textContent = (group.existing ? "New band" : "New source") + " · " +
                group.label + " · " + group.line + " · " + group.count + " observations";
            const line = document.createElement("div");
            line.className = "import-tools";
            const input = document.createElement("input");
            input.value = group.name;
            input.dataset.group = group.id;
            input.placeholder = "107.29+5.64";
            input.readOnly = group.existing;
            input.setAttribute("aria-label", "Source directory for " + group.label);
            const label = document.createElement("label");
            const check = document.createElement("input");
            check.type = "checkbox";
            check.disabled = !!group.blocked;
            check.onchange = () => {
                if (check.checked) approved.add(group.id);
                else approved.delete(group.id);
                for (const row of rows) {
                    if (row.group !== group.id) continue;
                    if (selectable(row)) selected.add(row.id);
                    else selected.delete(row.id);
                }
                draw();
            };
            input.oninput = () => {
                revision = null;
                approved.clear();
                for (const item of container.querySelectorAll('[type=checkbox]')) {
                    item.checked = false;
                    item.disabled = true;
                }
                for (const row of rows) if (row.group) selected.delete(row.id);
                message.textContent = "Check directory names again before confirming.";
                draw();
            };
            label.append(check, group.existing ? " Confirm new band and select group" :
                " Confirm new source and select group");
            line.append(input, "/" + group.band + "/", label);
            const warnings = document.createElement("p");
            warnings.textContent = group.warnings.join(" ");
            if (group.restored.length) {
                warnings.textContent += " Confirming includes these previously archived equal-time records: " +
                    group.restored.join(", ");
            }
            const blocked = document.createElement("p");
            blocked.textContent = group.blocked;
            section.append(heading, line, warnings, blocked);
            container.append(section);
        }
    }

    get("check").onclick = () => {
        const names = {};
        for (const input of get("groups").querySelectorAll("[data-group]")) {
            if (input.value && !input.readOnly) names[input.dataset.group] = input.value;
        }
        error.textContent = "";
        review(names);
    };

    function calibrationSummary(node, members) {
        const notes = [];
        const states = new Set(members.map(r => r.calibration).filter(Boolean));
        const units = new Set(members.map(r => r.intensity_unit).filter(Boolean));
        const warnings = members.filter(r => Object.keys(r.calibration_warnings || {}).length);
        if (states.size > 1) notes.push("Mixed calibration states.");
        const uncalibrated = members.filter(r => r.calibration === "Uncalibrated").length;
        if (uncalibrated) notes.push("Uncalibrated observations " + uncalibrated + ".");
        if (members.some(r => !["K", "Jy"].includes(r.intensity_unit))) {
            notes.push("Unknown or uncertain intensity units. Check FITS declarations.");
        }
        if (units.size) notes.push("Intensity units " + [...units].join(", ") + ".");
        if (warnings.length) notes.push("Outside calibration coverage " + warnings.length +
            ". Check the applied endpoint in Inspect.");
        node.hidden = !notes.length;
        node.textContent = notes.join(" ");
    }

    function summary() {
        const ready = rows.filter(selectable).length;
        const duplicates = rows.filter(r => r.status === "Duplicate").length;
        const additions = rows.filter(r => r.status === "Ready" ||
            (["New source", "New band"].includes(r.status) && !groups[r.group]?.blocked)).length;
        const replacements = rows.filter(replaceable).length;
        const conflicts = rows.filter(r => ["Filename conflict", "Ambiguous"].includes(r.status)).length;
        const unresolved = rows.length - additions - replacements - duplicates - conflicts;
        get("count").textContent = rows.length + " files · " + additions + " new (" + ready + " ready) · " +
            replacements + " replaceable · " + duplicates + (duplicates === 1 ? " duplicate · " : " duplicates · ") + conflicts + " conflicts · " +
            unresolved + " invalid or unresolved";
        if (flags.length) get("count").textContent += " · Flag lists " + flags.length;
        const files = [...rows, ...flags];
        get("transfer").textContent = files.length ? bytes(files.reduce((n, r) => n + (r.size_bytes || 0), 0)) +
            " transferred · " + files.filter(r => r.id).length + " validated" : "";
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
        const ready = rows.filter(selectable).length;
        const chosen = rows.filter(row => selected.has(row.id));
        const replacements = chosen.filter(replaceable).length;
        const additions = chosen.filter(selectable).length;
        get("selected").textContent = `All pages and statuses · ${additions} new selected` +
            (get("replacements") ? ` · ${replacements} replacements selected` : "");
        get("select").textContent = `Select all new (${ready})`;
        get("all").textContent = `Add all new (${ready})`;
        get("chosen").textContent = `Add selected (${additions})`;
        get("clear").textContent = `Deselect all (${selected.size})`;
        if (get("replacements")) {
            const total = rows.filter(replaceable).length;
            get("replacements").hidden = !total;
            get("select-replace").textContent = `Select all replacements (${total})`;
            get("replace-all").textContent = `Replace all (${total})`;
            get("replace-selected").textContent = `Replace selected (${replacements})`;
            get("replace-all").disabled = get("select-replace").disabled = busy || !revision || !total;
            get("replace-selected").disabled = busy || !revision || !replacements;
        }

        get("all").disabled = get("select").disabled = busy || !revision || !ready;
        get("clear").disabled = busy || !revision || !selected.size;
        get("chosen").disabled = busy || !revision || !additions;
        const permitted = flagControls();
        if (!permitted.all) get("all").disabled = true;
        if (!permitted.chosen) get("chosen").disabled = true;
        get("flags").inert = busy;
        get("keep").hidden = busy || !batch || ![...rows, ...flags].some(r => r.id);
        get("refresh").disabled = busy || !batch;
        picker.disabled = busy || !batch;
        for (const button of body.querySelectorAll("[data-replace]")) button.disabled = !revision || busy;
        body.inert = get("pages").inert = get("sources").inert = busy;
    }

    function button(text, action) {
        const node = document.createElement("button");
        node.className = "control";
        node.textContent = text;
        node.onclick = action;
        return node;
    }

    function comparison(row, {existing, incoming}) {
        const panel = get("comparison");
        const tbody = panel.querySelector("tbody");
        tbody.replaceChildren();
        const samples = existing.samples_sha256 === incoming.samples_sha256;
        panel.querySelector("p").textContent = (samples ?
            (row.spectral_match ? "Matching spectra. Only metadata or file encoding differs." :
                "Stored samples match. Check grid and units.") : "Stored polarization samples differ.") +
            (row.flagged ? " Archived exclusion retained." : " Observation stays unflagged.");
        const fields = [
            ["Filename", r => r.filename],
            ["Identified transition", () => row.identified_transition],
            ["Original declarations", "OBJECT MOLECULE"],
            ["UTC", "DATE-OBS"],
            ["MJD (UTC)", r => r.mjd_utc],
            ["BBC selection", "BBC1 BBC2 BBCID1 BBCID2"],
            ["REST (Hz)", "FREQ FREQ1 FREQ2 RESTFRQ RESTFREQ"],
            ["REST provenance", "RESTPOL RDECL1 RDECL2 RCORR1 RCORR2 TRNID1 TRNID2 TRNVER TRNSHA"],
            ["Calibration", "CALMETH1 CALMETH2 CALCOEF1 CALCOEF2 CALIB"],
            ["Intensity units", "TUNIT1 TUNIT2 BUNIT"],
            ["Channels", "NAXIS2"],
            ["Producer", "ORIGIN AUTHOR SOFTWARE CREATOR VERSION"],
            ["FITS SHA-256", r => r.sha256],
            ["Spectral SHA-256", r => r.spectral_sha256]
        ];
        for (const [label, field] of fields) {
            const tr = tbody.insertRow();
            tr.insertCell().textContent = label;
            for (const record of [existing, incoming]) {
                const cards = {...record.primary, ...record.header};
                const value = typeof field === "function" ? field(record) :
                    field.split(" ").filter(key => key in cards).map(key => key + " " + cards[key]).join(" · ");
                tr.insertCell().textContent = value || "Unavailable";
            }
        }
        panel.hidden = false;
    }

    async function inspect(row) {
        get("comparison").hidden = true;
        detail.querySelector("h2").textContent = row.path + " · " + row.status;
        const {id, reasons, blockers, warnings, status, ...metadata} = row;
        get("blockers").textContent = (blockers || reasons).join(" ") || "None";
        const notes = [...(warnings || []), ...(groups[row.group]?.warnings || [])];
        if (row.calibration === "Uncalibrated") notes.push("Uncalibrated observation.");
        for (const hand of Object.keys(row.calibration_warnings || {})) {
            notes.push(hand + " outside calibration coverage. Check the applied endpoint.");
        }
        get("warnings").textContent = notes.join(" ") || "None";
        const pre = detail.querySelector("pre");
        pre.textContent = JSON.stringify(metadata, null, 2);
        detail.dataset.key = id || "";
        detail.showModal();
        if (!id) return;
        try {
            const cards = await request(batch + "/files/" + id);
            if (detail.dataset.key !== id) return;
            if (cards.comparison) comparison(row, cards.comparison);
            delete cards.comparison;
            pre.textContent = JSON.stringify({...metadata, ...cards}, null, 2);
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
            check.disabled = !selectable(row) && !replaceable(row);
            check.checked = selected.has(row.id);
            check.onchange = () => {
                if (check.checked) selected.add(row.id);
                else selected.delete(row.id);
                controls();
            };
            const action = tr.insertCell();
            action.append(check);
            if (get("replacements")) {
                action.append(document.createElement("br"), replaceable(row) ? "Replace" :
                    selectable(row) ? "Add" : row.group && !groups[row.group]?.blocked ? "Review" : "Skip");
            }
            const header = row.header || {};
            for (const value of [row.path, header.OBJECT, header["DATE-OBS"], row.identified_transition, row.destination]) {
                tr.insertCell().textContent = value || "—";
            }
            const science = document.createElement("div");
            science.textContent = (row.calibration || "Calibration unknown") + " · " +
                (row.intensity_unit || "Unknown intensity units");
            if (row.snapshot) science.textContent += " · Staged copy only (SSDDR source changed or expired)";
            const warnings = Object.keys(row.calibration_warnings || {});
            if (warnings.length) science.textContent += " · " + warnings.join(", ") + " outside calibration coverage";
            if (row.rest_frequency_hz) tr.cells[4].append(" · " + row.rest_frequency_hz + " Hz");
            if (header.MOLECULE && row.identified_transition !== header.MOLECULE) {
                const note = document.createElement("div");
                note.textContent = "Original MOLECULE: " + header.MOLECULE;
                tr.cells[4].append(note);
            }
            tr.cells[4].append(science);
            const status = tr.insertCell();
            status.textContent = status.dataset.status = row.status;
            status.title = row.reasons.join(" ");
            const reason = (row.blockers || row.reasons)[0];
            if (reason) {
                const why = document.createElement("div");
                why.textContent = reason;
                status.append(why);
            }
            const actions = tr.insertCell();
            actions.append(button("Inspect", () => inspect(row)));
            if (replaceable(row)) {
                const note = document.createElement("div");
                note.textContent = (row.flagged ? "Flagged" : "Unflagged") +
                    (row.renamed ? " · Name differs" : "") + (row.spectral_match === undefined ?
                        " · Inspect samples" : row.spectral_match ? " · Matching spectra" : " · Spectral hash differs");
                status.append(note);
                const replace = button("Replace (1)", () => confirm([row], true));
                replace.dataset.replace = "";
                replace.title = "Replace " + row.destination + " with " + row.path;
                actions.append(replace);
            }
            actions.append(button("Unstage", () => remove(row)));
        }
        get("empty").hidden = !!rows.length;
        get("progress").max = rows.length || 1;
        get("progress").value = rows.length;
        summary();
        calibrationSummary(get("calibration"), rows);
        controls();
    }

    async function review(names) {
        const current = batch;
        busy = true;
        revision = null;
        controls();
        message.textContent = "Checking destinations, duplicate observations and flags…";
        try {
            const result = names ? await request(current + "/names", "POST", names) : await request(current);
            if (current !== batch) return;
            const snapshots = new Set(result.snapshot_only);
            for (const row of result.rows) row.snapshot = snapshots.has(row.id);
            rows = [...result.rows, ...rows.filter(r => !r.id)];
            if (rows.some(row => !row.id) || flags.some(flag => !flag.id)) {
                error.textContent = "Some uploads failed. Inspect those rows, remove them and add the files again.";
            }
            revision = result.revision;
            groups = result.groups || {};
            flags = [...(result.flags || []), ...flags.filter(f => !f.id)];
            flagReview();
            approved.clear();
            sourceReview();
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
                flags = flags.filter(f => f !== row);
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
                    const failure = {path: file.name, status: "Upload failed", size_bytes: sent,
                        reasons: [result?.error || "Transfer interrupted. Check the connection and add this file again."]};
                    if (file.name === flagName) flags.push(failure);
                    else rows.push(failure);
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
        const staged = [...rows, ...flags];
        const listCount = flags.length + files.filter(file => file.name === flagName).length;
        const existing = staged.reduce((n, r) => n + (r.size_bytes || 0), 0);
        const totalBytes = existing + files.reduce((n, file) => n + file.size, 0);
        const total = files.length + staged.length;
        if (total - listCount > limit || listCount > 32 || totalBytes > 256 * 1048576 ||
                files.some(file => file.name === flagName ? file.size > 1048576 : !file.size || file.size > 4194304)) {
            error.textContent = "Choose up to " + limit +
                " nonempty FITS files (4 MiB each) and 32 flag lists (1 MiB each), 256 MiB total. No files were added.";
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
            done: staged.length, sent: existing, transferred: staged.filter(r => r.id).length,
            validated: staged.filter(r => r.id).length, duplicates: rows.filter(r => r.status === "Duplicate").length,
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

    function confirm(rowsToAdd, replace = false) {
        if (busy || !revision || !rowsToAdd.length || confirmation.open) return;
        reviewed = {batch, revision};
        replacing = replace;
        document.getElementById("confirm-title").textContent = replace ?
            "Replace archived observations?" : "Import observations permanently?";
        get("commit").textContent = (replace ? "Confirm replacement" : "Confirm addition") + ` (${rowsToAdd.length})`;
        confirmation.toggleAttribute("data-replace", replace);
        get("notice").textContent = (replace ?
            "The archive will retain each previous FITS version privately. Filenames and flags will stay unchanged. " +
            "Check the identity of every renamed observation. Staged flag lists will not be applied. " :
            "This adds original files to the live archive. ") +
            (replace || rows.some(replaceable) ? "Other files stay staged. " : "Unselected files will be discarded. ") +
            "Open datasets will stay unchanged.";
        pending = rowsToAdd.map(r => r.id);
        pendingSources = {};
        for (const row of rowsToAdd) {
            if (row.group) pendingSources[row.group] = groups[row.group].name;
        }
        const sources = [...new Set(rowsToAdd.map(r => r.header.OBJECT + " · " + r.destination.split("/").slice(0, 2).join("/")))];
        confirmation.querySelector("p").textContent = (replace ? "Observations to replace " : "Observations to import ") +
            pending.length + " · Affected sources " + sources.length + (replace ?
                " · Flagged " + rowsToAdd.filter(r => r.flagged).length +
                " · Different filenames " + rowsToAdd.filter(r => r.renamed).length : "");
        const affected = rowsToAdd.map(row => {
            const identity = row.header.OBJECT + " · " + row.header["DATE-OBS"] +
                (row.snapshot ? " · Staged copy only (SSDDR source changed or expired)" : "");
            const incoming = row.path + " · " + row.sha256.slice(0, 12);
            return identity + "\n" + (replace
                ? `Existing · ${row.destination} · ${row.previous_sha256.slice(0, 12)} · ${row.flagged ? "flagged" : "unflagged"}\nIncoming · ${incoming}`
                : `Add · ${row.path} → ${row.destination}`);
        });
        confirmation.querySelector("ul").replaceChildren(...affected.map(source => {
            const li = document.createElement("li");
            li.textContent = source;
            return li;
        }));
        pendingFlags = {};
        const summaries = get("flag-summary");
        summaries.replaceChildren();
        for (const flag of replace ? [] : flags) {
            const members = rowsToAdd.filter(row => scope(row.group) === scope(flag.group));
            pendingFlags[flag.id] = members[0].group;
            const paragraph = document.createElement("p");
            paragraph.textContent = flagSummary(flag, members);
            summaries.append(paragraph);
        }
        const covered = new Set(flags.map(flag => scope(flag.group)));
        for (const key of Object.keys(pendingSources)) {
            if (covered.has(scope(key))) continue;
            covered.add(scope(key));
            const paragraph = document.createElement("p");
            paragraph.textContent = groups[key].name + "/" + groups[key].band +
                " · No flag list supplied. All imported observations will be active.";
            summaries.append(paragraph);
        }
        calibrationSummary(get("calibration-summary"), rowsToAdd);
        confirmation.showModal();
    }

    async function updateProgress(current) {
        if (!busy || current !== batch) return;
        try {
            const progress = await request(current + "/progress");
            if (busy && current === batch) {
                get("progress").value = progress.completed;
                message.textContent = progress.stage + " · " + progress.completed + " / " + pending.length;
            }
        } catch { /* The confirmation response reports the final outcome. */ }
    }

    get("commit").onclick = async () => {
        if (busy || !confirmation.open) return;
        confirmation.close();
        if (reviewed.batch !== batch || reviewed.revision !== revision) {
            revision = null;
            error.textContent = "Selection changed. Refresh review and confirm again.";
            controls();
            return;
        }
        busy = true;
        controls();
        get("cancel").disabled = true;
        error.textContent = "";
        message.textContent = "Verifying the archive and publishing observations…";
        let timer;
        if (replacing) {
            get("progress").max = pending.length;
            get("progress").value = 0;
            timer = setInterval(updateProgress, 1000, batch);
        }
        try {
            const data = replacing ? {revision, selected: pending, confirm: "replace"} :
                {revision, selected: pending, sources: pendingSources, flags: pendingFlags, confirm: "import"};
            const result = await request(batch + "/confirm", "POST", data);
            clearInterval(timer);
            if (result.remaining) {
                document.dispatchEvent(new Event("archive-imported"));
                selected.clear();
                await review();
                if (revision) message.textContent = (replacing ? "Replaced " : "Imported ") +
                    result.committed.length + (result.committed.length === 1 ? " observation." : " observations.") +
                    " Review the remaining files. Reopen to see changes.";
                return;
            }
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
                const duplicates = rows.filter(r => r.status === "Duplicate").length;
                const conflicts = rows.filter(r => ["Filename conflict", "Possible re-reduction", "Ambiguous"]
                    .includes(r.status)).length;
                const skipped = rows.length - count - duplicates - conflicts;
                message.textContent = (replacing ? "Replaced " : "Imported ") + count + (count === 1 ? " observation. " : " observations. ") +
                    "Duplicates " + duplicates + " · Conflicts " + conflicts + " · Skipped " + skipped + ". " +
                    (result.flag_lists ? "Flag lists imported " + result.flag_lists + ". " : "") +
                    "Reopen the dataset to use the updated archive.";
            }
            document.dispatchEvent(new Event("archive-imported"));
        } catch (e) {
            error.textContent = e.message;
            revision = null;
            message.textContent = "Check Archive and refresh the review before retrying.";
        } finally {
            busy = false;
            clearInterval(timer);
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

    async function openReview(staged) {
        busy = true;
        batch = revision = null;
        transfers = new Set();
        rows = [];
        groups = {};
        flags = [];
        flagReview();
        approved = new Set();
        sourceReview();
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
            batch = "/" + (staged || (await request("", "POST")).batch);
            await review();
        } catch (e) {
            message.textContent = "";
            error.textContent = e.message;
        } finally {
            get("cancel").disabled = false;
        }
    }

    document.addEventListener("click", event => {
        if (event.target.closest("#add-observations")) openReview();
    });
    dialog.addEventListener("review-staged", event => openReview(event.detail));
    get("keep").onclick = () => dialog.close();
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
    get("select").onclick = () => { for (const row of rows.filter(selectable)) selected.add(row.id); draw(); };
    get("clear").onclick = () => { selected.clear(); draw(); };
    get("chosen").onclick = () => confirm(rows.filter(r => selectable(r) && selected.has(r.id)));
    if (get("replacements")) {
        get("select-replace").onclick = () => {
            for (const row of rows.filter(replaceable)) selected.add(row.id);
            draw();
        };
        get("replace-selected").onclick = () => confirm(rows.filter(r => replaceable(r) && selected.has(r.id)), true);
        get("replace-all").onclick = () => confirm(rows.filter(replaceable), true);
    }
    get("all").onclick = () => confirm(rows.filter(selectable));
    get("back").onclick = () => confirmation.close();
    detail.querySelector("button").onclick = () => detail.close();
    get("refresh").onclick = () => { error.textContent = ""; review(); };
    get("cancel").onclick = cancel;
    dialog.oncancel = event => { event.preventDefault(); cancel(); };
})();
