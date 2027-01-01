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
                if (page) {
                    preserveCatalogue(page, next);
                    page.replaceWith(next);
                }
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

function preserveCatalogue(previous, next) {
    const form = next.querySelector("#archive-form");
    if (!form) return;
    next.querySelector("#archive-search").value = previous.querySelector("#archive-search")?.value || "";
    // An empty filter still belongs to the displayed transition on return.
    const id = previous.querySelector("[name=dataset_id]")?.value ||
        previous.querySelector("#archive-aliases input")?.value;
    const directory = previous.querySelector("input[name=source]:checked")?.dataset.directory;
    const band = previous.querySelector("#archive-bands [aria-selected=true]")?.dataset.band;
    const entries = [...next.querySelectorAll("[data-id]")];
    const same = entries.filter(node => directory && node.closest("label").querySelector("input").dataset.directory === directory);
    const saved = entries.find(node => node.dataset.id === id) || same.find(node => node.dataset.band === band) || same[0];
    form.elements.dataset_id.value = saved?.dataset.id || "";
    const boxes = [...previous.querySelectorAll("#archive-aliases input")];
    if (boxes.some(box => !box.checked) && saved?.dataset.id === id) {
        form.savedAliases = new Set(boxes.filter(box => box.checked).map(box => box.value));
    }
}

// Only bounded, indexed summaries cross the browser boundary during filtering.
function renderAliasSummary(article, selected, kind) {
    const node = (tag, text) => {
        const element = document.createElement(tag);
        element.textContent = text;
        return element;
    };
    const total = selected.reduce((sum, item) => sum + item.count, 0);
    const excluded = selected.every(item => item.excluded !== null) ?
        selected.reduce((sum, item) => sum + item.excluded, 0) : null;
    const values = field => [...new Set(selected.flatMap(item => item.summary[field]))];
    const equipment = field => [...new Set(selected.flatMap(item =>
        item.summary[field].length ? item.summary[field] : ["Unavailable"]))];
    const fields = [
        ["Original source labels (OBJECT)", selected.map(item => item.source)],
        ["Approved aliases", values("aliases")], ["Catalogue identifiers", values("catalogue_ids")],
        ["Molecule", values("molecule")], ["Transition", [selected[0].transition]],
        ["Rest frequencies", values("frequencies_hz").sort((a, b) => a - b).map(hz => hz + " Hz")],
        ["Telescope", equipment("telescopes")], ["Instrument", equipment("instruments")]
    ];
    const mismatches = selected.reduce((sum, item) => sum + item.filename_mismatches, 0);
    if (mismatches) fields.push(["Filename labels differing from OBJECT", [mismatches.toLocaleString("en")]]);
    const declarations = selected.reduce((sum, item) => sum + item.molecule_mismatches, 0);
    if (declarations) fields.push(["Historical MOLECULE declarations differing from transition", [declarations.toLocaleString("en")]]);
    article.querySelector("dl").replaceChildren(...fields.map(([title, list]) => {
        const div = document.createElement("div");
        div.append(node("dt", title), node("dd", list.map(v => v ?? "Unavailable").join(", ") || "Unavailable"));
        return div;
    }));
    const positions = new Map();
    const recent = [];
    let first = selected[0];
    for (const item of selected) {
        if (item.first < first.first) first = item;
        item.summary.recent.forEach(([utc, name], i) => recent.push({utc, name, mjd: item.dates[i]}));
        for (const [position, count] of item.summary.coordinates) {
            const key = JSON.stringify(position);
            if (!positions.has(key)) positions.set(key, {...position, count: 0});
            positions.get(key).count += count;
        }
    }
    article.querySelector(".archive-warning").hidden = positions.size < 2;
    article.querySelector(".archive-positions").replaceChildren(...Array.from(positions.values(), pos => {
        const div = document.createElement("div");
        for (const [label, value] of [["RA", pos.ra], ["Dec", pos.dec], ["Frame", pos.frame], ["Equinox", pos.equinox]]) {
            div.append(node("span", label + " " + (value ?? "Unavailable")));
        }
        const count = node("span", pos.count.toLocaleString("en") + (pos.count === 1 ? " observation" : " observations"));
        count.className = "muted";
        div.append(count);
        return div;
    }));
    recent.sort((a, b) => b.mjd - a.mjd);
    article.querySelector(".archive-count").textContent =
        `${total.toLocaleString("en")} ${kind} observations before flag filtering` +
        (excluded === null ? "" : ` · ${excluded.toLocaleString("en")} excluded`);
    article.querySelector(".archive-dates").textContent = first.summary.first_utc + " to " + recent[0].utc + " UTC";
    article.querySelector("tbody").replaceChildren(...recent.slice(0, 5).map(({utc, name}) => {
        const row = document.createElement("tr");
        row.append(node("td", utc), node("td", name));
        return row;
    }));
}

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
    const summaries = new Map([...panel.querySelectorAll("article[data-summary]")].map(node => [node.dataset.summary, node]));
    const union = page.querySelector("#archive-union");
    const filters = new Map(Object.entries(JSON.parse(page.querySelector("#archive-filters").textContent)));
    const popup = page.querySelector("#object-filter");
    const aliases = page.querySelector("#archive-aliases");
    const rows = [...choices.querySelectorAll("input")].map(radio => {
        const groups = new Map();
        const entries = [...radio.parentNode.querySelectorAll("[data-id]")].map(node => {
            const {id, band, terms} = node.dataset;
            const names = JSON.parse(terms);
            const [source, display, transition] = names;
            const item = {id, band, source, directory: radio.dataset.directory, count: Number(node.dataset.count),
                          excluded: JSON.parse(node.dataset.excluded), frequencies: JSON.parse(node.dataset.frequencies),
                          title: display || source, transition, ...filters.get(id),
                          terms: names.map(term => term.toLowerCase())};
            const key = filters.has(id) ? JSON.stringify([band, transition]) : id;
            if (!groups.has(key)) groups.set(key, []);
            item.group = groups.get(key);
            item.group.push(item);
            return item;
        });
        return {radio, directory: radio.dataset.directory, entries};
    });
    let selectedIds = [];
    const checkFlags = page.querySelector("#check-flags");
    const restore = page.querySelector("#restore-objects");
    const clearSearch = page.querySelector("#clear-search");
    const downloadFits = bindArchiveDownload(page, () => selectedIds);
    clearSearch.onclick = () => {
        search.value = "";
        filter();
        search.focus();
    };
    restore.onclick = () => {
        page.querySelector("#alias-all").click();
        popup.querySelector("summary").focus();
    };
    let active;
    let group;

    function updateAliases() {
        const selected = group.length === 1 ? group : group.filter((item, i) => aliases.children[i].firstChild.checked);
        selectedIds = selected.map(item => item.id);
        form.elements.dataset_id.value = selectedIds[0] || "";
        const count = selected.reduce((sum, item) => sum + item.count, 0);
        const total = group.reduce((sum, item) => sum + item.count, 0);
        const excluded = selected.some(item => item.excluded === null) ? null :
            selected.reduce((sum, item) => sum + item.excluded, 0);
        const {directory, band, transition} = group[0];
        const hz = [...new Set((selected.length ? selected : group).flatMap(item => item.frequencies))].sort((a, b) => a - b);
        page.querySelector("#selection-scope").textContent =
            [directory, band, transition, hz.length ? hz.join(", ") + " Hz" : "",
             "FITS OBJECT · " + (selected.map(item => item.source).join(", ") || "none")].filter(Boolean).join(" · ");
        page.querySelector("#selection-count").textContent = `${count} of ${total} observations · ` +
            (excluded === null ? `Open up to ${count} after flags` : `Open ${count - excluded} (${excluded} flagged)`) +
            ` · Download from ${count} originals`;
        checkFlags.hidden = excluded !== null;
        restore.hidden = selected.length === group.length;
        downloadFits.disabled = !count;
        submit.disabled = !count || excluded === count;
        status.textContent = !count ? "No observations selected. Choose All OBJECTs or edit the Object filter." :
            excluded === count ? "All selected observations are flagged. Change the selection or download originals." : "";
        if (!popup.hidden) {
            const scope = selected.length === group.length ? "All aliases" :
                selected.length === 1 ? selected[0].source : selected.length + " aliases";
            popup.querySelector("summary").textContent = `Object filter: ${scope} (${count.toLocaleString("en")})`;
        }
        if (active) active.hidden = true;
        if (group.length > 1) detail.querySelector("h2").textContent =
            selected.length === 1 ? selected[0].title : group[0].transition;
        if (!selected.length) return;
        active = selected.length === 1 ? summaries.get(selected[0].id) : union;
        if (active === union) renderAliasSummary(union, selected, panel.dataset.kind);
        active.hidden = false;
    }

    function selectionBody() {
        const body = new URLSearchParams(new FormData(form));
        for (const id of selectedIds.slice(1)) body.append("dataset_id", id);
        return body;
    }

    checkFlags.onclick = async () => {
        const ids = selectedIds;
        checkFlags.disabled = submit.disabled = true;
        try {
            const response = await fetch(form.dataset.flags, {method: "POST", body: selectionBody(),
                headers: {"X-Archive-Catalogue": form.dataset.catalogue}});
            const data = await response.json();
            if (selectedIds !== ids || !page.isConnected) return;
            if (!response.ok) throw new Error(data.error);
            for (const item of group) if (ids.includes(item.id)) item.excluded = data.counts[item.id];
            updateAliases();
            (submit.disabled ? downloadFits : submit).focus();
        } catch (error) {
            if (selectedIds === ids) {
                status.textContent = error.message;
                submit.disabled = false;
            }
        } finally {
            checkFlags.disabled = false;
        }
    };
    aliases.addEventListener("change", updateAliases);
    for (const action of ["all", "clear"]) {
        page.querySelector("#alias-" + action).onclick = () => {
            for (const input of aliases.querySelectorAll("input")) input.checked = action === "all";
            updateAliases();
        };
    }
    popup.addEventListener("keydown", event => {
        if (event.key === "Escape") {
            popup.open = false;
            popup.querySelector("summary").focus();
        }
    });
    page.addEventListener("click", event => {
        if (!popup.contains(event.target)) popup.open = false;
    });

    function select(row, entry) {
        status.textContent = "";
        detail.hidden = submit.disabled = !entry;
        empty.hidden = !!entry;
        popup.open = false;
        form.elements.dataset_id.value = "";
        if (!entry) {
            group = selectedIds = [];
            aliases.replaceChildren();
            downloadFits.disabled = true;
            return;
        }
        row.radio.checked = true;
        group = entry.group;
        popup.hidden = group.length === 1;
        aliases.replaceChildren();
        if (!popup.hidden) {
            for (const item of group) {
                const label = document.createElement("label");
                const input = document.createElement("input");
                input.type = "checkbox";
                input.value = item.id;
                input.checked = true;
                label.append(input, `${item.source} (${item.count.toLocaleString("en")})`);
                aliases.append(label);
            }
        }
        if (group.length === 1) detail.querySelector("h2").textContent = entry.title;
        updateAliases();
        detail.querySelector("#archive-directory").textContent = row.directory || "Source directory unavailable";
        for (const tab of bands.children) {
            const selected = tab.dataset.band === entry.band;
            tab.setAttribute("aria-selected", String(selected));
            tab.tabIndex = selected ? 0 : -1;
            if (selected) panel.setAttribute("aria-labelledby", tab.id);
        }
        const options = row.entries.filter(item => item.band === entry.band && item === item.group[0]);
        selector.parentNode.hidden = options.length === 1;
        selector.replaceChildren(...options.map(item => new Option(item.transition, item.id)));
        selector.value = group[0].id;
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
    if (form.savedAliases && group?.length > 1) {
        for (const box of aliases.querySelectorAll("input")) box.checked = form.savedAliases.has(box.value);
        updateAliases();
    }
    form.addEventListener("submit", async event => {
        event.preventDefault();
        if (submit.disabled) return;
        const body = selectionBody();
        popup.inert = bands.inert = selector.disabled = choices.disabled = search.disabled = submit.disabled =
            checkFlags.disabled = restore.disabled = downloadFits.disabled = true;
        status.textContent = "Verifying and opening archive observations…";
        try {
            const response = await fetch(form.action, {method: "POST", body, headers: {
                Accept: "application/json", "X-Archive-Catalogue": form.dataset.catalogue,
            }});
            const data = await response.json();
            if (!page.isConnected) return;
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
        popup.inert = bands.inert = selector.disabled = choices.disabled = search.disabled = submit.disabled =
            checkFlags.disabled = restore.disabled = downloadFits.disabled = false;
    });
}
