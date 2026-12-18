"use strict";

(() => {
    const dialog = document.getElementById("archive-dialog");
    const form = document.getElementById("archive-form");
    const status = document.getElementById("archive-status");
    const submit = form.querySelector("[type=submit]");
    const choices = form.querySelector("fieldset");
    const cancel = document.getElementById("cancel-archive");

    document.getElementById("open-archive").addEventListener("click", () => {
        status.textContent = "";
        dialog.showModal();
    });
    cancel.addEventListener("click", () => dialog.close());
    dialog.addEventListener("cancel", event => {
        if (cancel.disabled) event.preventDefault();
    });
    form.addEventListener("change", () => { submit.disabled = !form.checkValidity(); });
    form.addEventListener("submit", async event => {
        event.preventDefault();
        if (submit.disabled) return;
        const body = new URLSearchParams(new FormData(form));
        choices.disabled = submit.disabled = cancel.disabled = true;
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
        choices.disabled = submit.disabled = cancel.disabled = false;
    });
})();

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
