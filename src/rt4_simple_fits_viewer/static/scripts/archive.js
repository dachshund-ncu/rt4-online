"use strict";

(() => {
    const viewer = document.getElementById("viewer");
    const link = document.getElementById("open-archive");
    const back = document.getElementById("return-viewer");
    let page = document.getElementById("archive");
    if (page) {
        bindCatalogue(page);
        return;
    }
    if (!link || !viewer.dataset.datasetUrl) return;

    // Keep an active viewer mounted so returning also restores zoom and selection.
    const title = document.title;
    function navigate() {
        const browsing = location.pathname === link.pathname;
        viewer.hidden = document.getElementById("viewer-actions").hidden =
            document.getElementById("open-help").hidden = browsing;
        page.hidden = back.hidden = !browsing;
        document.title = browsing ? `Archive · ${title}` : title;
        (browsing ? page.querySelector("input[type=search]") : link)?.focus();
    }

    let loading = false;
    link.addEventListener("click", async event => {
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        if (loading) return;
        loading = true;
        try {
            if (!page || page.hasAttribute("data-live")) {
                const response = await fetch(link.href);
                const doc = new DOMParser().parseFromString(await response.text(), "text/html");
                const next = doc.getElementById("archive");
                if (!response.ok || !next) {
                    location.assign(link.href);
                    return;
                }
                // A stale viewer must not silently acquire another tab's revision.
                const revision = next.querySelector("[name=revision]");
                if (revision) revision.value = document.querySelector("#viewer-actions [name=revision]").value;
                if (page) page.replaceWith(next);
                else {
                    document.body.append(next);
                    window.addEventListener("popstate", navigate);
                }
                page = next;
                bindCatalogue(page);
            }
            history.pushState(null, "", link.href);
            navigate();
        } catch {
            location.assign(link.href);
        } finally {
            loading = false;
        }
    });
    back.addEventListener("click", event => {
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        history.back();
    });
})();

function bindCatalogue(page) {
    const form = page.querySelector("#archive-form");
    if (!form) return;
    const status = page.querySelector("#archive-status");
    const submit = form.querySelector("[type=submit]");
    const choices = page.querySelector("fieldset");
    const search = page.querySelector("#archive-search");
    const detail = page.querySelector(".archive-detail");
    const empty = page.querySelector("#archive-empty");
    const bands = page.querySelector("#archive-bands");
    const selector = page.querySelector("#archive-dataset");
    const panel = page.querySelector("#archive-panel");
    const summaries = new Map([...panel.querySelectorAll("article")].map(node => [node.dataset.summary, node]));
    const rows = [...choices.querySelectorAll("input")].map(radio => ({
        radio,
        directory: radio.dataset.directory,
        entries: [...radio.parentNode.querySelectorAll("[data-id]")].map(node => {
            const {id, band, terms} = node.dataset;
            const names = JSON.parse(terms);
            const [source, display, transition] = names;
            const label = display && display !== source ? display + " · " + source : source;
            return {id, band, title: display || source, option: label + " · " + transition,
                    terms: names.map(term => term.toLowerCase())};
        }),
    }));
    let active;

    function select(row, entry) {
        status.textContent = "";
        detail.hidden = submit.disabled = !entry;
        empty.hidden = !!entry;
        if (active) active.hidden = true;
        form.elements.dataset_id.value = entry?.id || "";
        if (!entry) return;
        row.radio.checked = true;
        active = summaries.get(entry.id);
        active.hidden = false;
        detail.querySelector("h2").textContent = entry.title;
        detail.querySelector("#archive-directory").textContent = row.directory || "Source directory unavailable";
        for (const tab of bands.children) {
            const selected = tab.dataset.band === entry.band;
            tab.setAttribute("aria-selected", String(selected));
            tab.tabIndex = selected ? 0 : -1;
            if (selected) panel.setAttribute("aria-labelledby", tab.id);
        }
        const options = row.entries.filter(item => item.band === entry.band);
        selector.parentNode.hidden = options.length === 1;
        selector.replaceChildren(...options.map(item => new Option(item.option, item.id)));
        selector.value = entry.id;
        selector.onchange = () => select(row, options.find(item => item.id === selector.value));
    }

    function show(row, entry) {
        bands.replaceChildren();
        if (row) {
            for (const band of new Set(row.entries.map(item => item.band))) {
                const tab = document.createElement("button");
                tab.type = "button";
                tab.dataset.band = band;
                tab.id = "band-" + (band || "unknown");
                tab.textContent = band || "Band unavailable";
                tab.setAttribute("role", "tab");
                tab.setAttribute("aria-controls", panel.id);
                tab.onclick = () => {
                    if (tab.getAttribute("aria-selected") !== "true") {
                        select(row, row.entries.find(item => item.band === band));
                    }
                };
                bands.append(tab);
            }
        }
        select(row, entry);
    }

    bands.addEventListener("keydown", event => {
        const tabs = [...bands.children];
        const i = tabs.indexOf(event.target);
        const next = {ArrowLeft: (i + tabs.length - 1) % tabs.length, ArrowRight: (i + 1) % tabs.length,
                      Home: 0, End: tabs.length - 1}[event.key];
        if (next === undefined) return;
        event.preventDefault();
        tabs[next].click();
        tabs[next].focus();
    });

    function filter(preferred) {
        const query = search.value.trim().toLowerCase();
        // Only directory labels have an optional Galactic prefix. Keep OBJECT and aliases literal.
        const label = query.replace(/^g(?=\d)/, "");
        let best;
        for (const row of rows) {
            const directory = row.directory.replace(/^g/i, "");
            const exact = query && row.entries.find(item => item.terms.includes(query));
            const partial = row.entries.find(item => item.terms.some(term => term.includes(query)));
            const match = exact || partial || (directory.includes(label) && row.entries[0]);
            row.radio.parentNode.hidden = row.radio.disabled = !match;
            if (!match) {
                row.radio.checked = false;
                continue;
            }
            const saved = row.entries.find(item => item.id === preferred);
            row.match = saved || match;
            // Exact names win over substrings, even in a currently selected row.
            const exactMatch = exact || (query && directory === label);
            const score = saved ? 3 : exactMatch ? 2 : 1;
            if (!best || score > best.score || (score === best.score && row.radio.checked)) {
                best = {row, score};
            }
        }
        show(best?.row, best?.row.match);
        best?.row.radio.scrollIntoView({block: "nearest"});
    }
    search.addEventListener("input", () => filter());
    choices.addEventListener("change", event => {
        const row = rows.find(item => item.radio === event.target);
        show(row, row.match);
    });
    filter(form.elements.dataset_id.value);
    form.addEventListener("submit", async event => {
        event.preventDefault();
        if (submit.disabled) return;
        const body = new URLSearchParams(new FormData(form));
        bands.inert = selector.disabled = choices.disabled = search.disabled = submit.disabled = true;
        status.textContent = "Verifying and opening archive observations…";
        try {
            const response = await fetch(form.action, {method: "POST", body, headers: {Accept: "application/json"}});
            const data = await response.json();
            if (response.ok && data.location) {
                if (document.getElementById("applications")) {
                    document.dispatchEvent(new CustomEvent("archive-opened", {detail: data.location}));
                } else location.assign(data.location);
                return;
            }
            status.textContent = data.error?.message || "The archive dataset could not be opened.";
        } catch {
            status.textContent = "Could not confirm the archive load. Reload the page to check your workspace.";
        }
        bands.inert = selector.disabled = choices.disabled = search.disabled = submit.disabled = false;
    });
}

(() => {
    const dialog = document.getElementById("archive-flags");
    if (!dialog) return;
    const form = dialog.querySelector("form");
    const list = form.querySelector("fieldset");
    const search = form.querySelector("[type=search]");
    const status = form.querySelector("[role=status]");
    const submit = form.querySelector("[type=submit]");
    const restore = form.querySelector("[type=reset]");
    const cancel = form.querySelector("[type=button]");
    let unmatched;

    function summary() {
        const count = list.querySelectorAll(":checked").length;
        status.textContent = `${count} of ${list.childElementCount} excluded · ${unmatched} unmatched archive names`;
    }

    document.getElementById("open-archive-flags").addEventListener("click", async () => {
        search.value = "";
        list.replaceChildren();
        cancel.disabled = restore.disabled = submit.disabled = true;
        status.textContent = "Loading observations…";
        dialog.showModal();
        try {
            const response = await fetch(form.action);
            const data = await response.json();
            if (!response.ok) {
                status.textContent = data.error.message;
                return;
            }
            unmatched = data.unmatched;
            const rows = document.createDocumentFragment();
            data.observations.forEach((item, index) => {
                const row = document.createElement("label");
                row.className = "flex items-center gap-2";
                const box = document.createElement("input");
                box.type = "checkbox";
                box.name = "excluded";
                box.value = item.id;
                box.defaultChecked = item.archived;
                box.checked = item.excluded;
                row.append(box, `${index + 1} · ${item.filename}${item.archived ? " · Archived flag" : ""}`);
                rows.append(row);
            });
            list.append(rows);
            summary();
            restore.disabled = submit.disabled = false;
        } catch {
            status.textContent = "Could not load the observation flags. Reload the workspace and try again.";
        } finally {
            cancel.disabled = false;
        }
    });
    function filterRows() {
        const query = search.value.toLowerCase();
        for (const row of list.children) row.hidden = !row.textContent.toLowerCase().includes(query);
    }
    search.addEventListener("input", filterRows);
    list.addEventListener("change", summary);
    form.addEventListener("reset", () => requestAnimationFrame(() => { filterRows(); summary(); }));
    cancel.addEventListener("click", () => dialog.close());
    dialog.addEventListener("cancel", event => {
        if (cancel.disabled) event.preventDefault();
    });
    form.addEventListener("submit", async event => {
        event.preventDefault();
        if (submit.disabled) return;
        const body = new URLSearchParams(new FormData(form));
        list.disabled = submit.disabled = restore.disabled = cancel.disabled = true;
        status.textContent = "Applying flags…";
        try {
            const response = await fetch(form.action, {method: "POST", body});
            const data = await response.json();
            if (response.ok && data.location) {
                location.assign(data.location);
                return;
            }
            status.textContent = data.error.message;
        } catch {
            status.textContent = "Could not confirm the changes. Reload the page to check your workspace.";
        }
        list.disabled = submit.disabled = restore.disabled = cancel.disabled = false;
    });
})();
