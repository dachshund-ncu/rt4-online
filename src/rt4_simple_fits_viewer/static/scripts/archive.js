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
    if (!viewer.dataset.datasetUrl) return;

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
    const radios = [...choices.querySelectorAll("input")];

    function select() {
        const current = choices.querySelector(":checked");
        detail.hidden = submit.disabled = !current;
        empty.hidden = !!current;
        status.textContent = "";
        if (!current) return;
        detail.querySelector("h2").textContent = current.parentNode.querySelector("strong").textContent;
        const id = current.getAttribute("aria-controls");
        for (const article of detail.querySelectorAll("article")) article.hidden = article.id !== id;
    }

    function filter() {
        const query = search.value.trim().toLowerCase();
        for (const radio of radios) {
            const row = radio.parentNode;
            const match = (row.textContent + " " + row.dataset.search).toLowerCase().includes(query);
            row.hidden = radio.disabled = !match;
            if (!match) radio.checked = false;
        }
        const first = radios.find(radio => !radio.disabled);
        if (first && !choices.querySelector(":checked")) first.checked = true;
        select();
    }
    search.addEventListener("input", filter);
    choices.addEventListener("change", select);
    // Enter on a radio must not implicitly activate the form's submit button.
    choices.addEventListener("keydown", event => {
        if (event.key === "Enter") event.preventDefault();
    });
    filter();
    form.addEventListener("submit", async event => {
        event.preventDefault();
        if (submit.disabled) return;
        const body = new URLSearchParams(new FormData(form));
        choices.disabled = search.disabled = submit.disabled = true;
        status.textContent = "Verifying and opening archive observations…";
        try {
            const response = await fetch(form.action, {method: "POST", body, headers: {Accept: "application/json"}});
            const data = await response.json();
            if (response.ok && data.location) {
                location.assign(data.location);
                return;
            }
            status.textContent = data.error?.message || "The archive dataset could not be opened.";
        } catch {
            status.textContent = "Could not confirm the archive load. Reload the page to check your workspace.";
        }
        choices.disabled = search.disabled = submit.disabled = false;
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
