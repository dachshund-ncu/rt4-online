"use strict";

// The controls survive revision changes. Only the science controller is replaced.
const observationFlags = (() => {
    const get = id => document.getElementById(id);
    const dialog = get("archive-flags");
    const form = dialog.querySelector("form");
    const list = form.querySelector("fieldset");
    const search = form.querySelector("[type=search]");
    const status = form.querySelector("[role=status]");
    const submit = form.querySelector("[type=submit]");
    const restore = form.querySelector("[type=reset]");
    const cancel = form.querySelector("[type=button]");
    const open = get("open-archive-flags");
    const apply = get("apply-flags");
    const confirm = get("confirm-flags");
    const persist = get("persist-flags");
    const action = get("workspace-action");
    const suffix = form.action.endsWith("/archive-flags") ? "/archive-flags" : "/session-flags";
    let selection, busy = false;

    function summary() {
        const count = list.querySelectorAll(":checked").length;
        const total = list.childElementCount;
        const changed = selection.observations.some((item, i) => item.excluded !== list.children[i].firstChild.checked);
        const pending = selection.observations.some((item, i) => item.archived !== list.children[i].firstChild.checked);
        status.textContent = count === total ? "Keep at least one observation active." :
            `${count} of ${total} excluded · ${selection.unmatched} unmatched archive names`;
        submit.disabled = !changed || count === total;
        apply.disabled = !selection.writable || !pending || count === total;
        restore.disabled = !(selection.added || selection.restored || changed);
    }

    async function request(url, body) {
        const response = await fetch(url, body ? {method: "POST", body} : {});
        const data = await response.json();
        if (!response.ok) throw new Error(data.error.message);
        return data;
    }

    function credentials() {
        return new URLSearchParams({csrf: form.elements.csrf.value, revision: form.elements.revision.value});
    }

    function indicator(data) {
        const pending = data.added || data.restored;
        const label = data.source ? "Unsaved changes" : "Session only";
        open.textContent = `Flags (${data.count})${pending ? " · " + label : ""}…`;
    }

    async function run(target, task) {
        if (busy) return;
        busy = true;
        open.disabled = form.inert = persist.disabled = get("cancel-flags").disabled = true;
        try {
            await task();
        } catch (error) {
            target.textContent = error instanceof TypeError || error instanceof SyntaxError
                ? "Could not verify the flag state. Reload the viewer before retrying." : error.message;
        } finally {
            busy = false;
            open.disabled = form.inert = persist.disabled = get("cancel-flags").disabled = false;
        }
    }

    open.addEventListener("click", () => run(status, async () => {
        search.value = "";
        get("flag-access").textContent = "";
        list.replaceChildren();
        selection = null;
        submit.disabled = restore.disabled = apply.disabled = true;
        status.textContent = "Loading observations…";
        dialog.showModal();
        selection = await request(form.action);
        const rows = document.createDocumentFragment();
        selection.observations.forEach((item, index) => {
            const row = document.createElement("label");
            row.className = "flex items-center gap-2";
            const box = document.createElement("input");
            box.type = "checkbox";
            box.name = "excluded";
            box.value = item.id;
            box.checked = item.excluded;
            const rest = item.rest_frequency_hz ? " · " + item.rest_frequency_hz + " Hz" : "";
            row.append(box, `${index + 1} · ${item.filename} · ${item.source}${rest} · ${item.unit_label}${item.archived ? " · Archived flag" : ""}`);
            rows.append(row);
        });
        list.append(rows);
        get("flag-access").textContent = selection.writable ?
            (selection.scopes > 1 ? `Changes use ${selection.scopes} independent flag lists. ` : "") +
            "Apply flags requires confirmation and saves these exclusions for future archive users." :
            "Session only. Permanent archive changes are unavailable for this dataset or connection.";
        summary();
    }));

    search.addEventListener("input", () => {
        const query = search.value.toLowerCase();
        for (const row of list.children) row.hidden = !row.textContent.toLowerCase().includes(query);
    });
    list.addEventListener("change", summary);
    cancel.addEventListener("click", () => dialog.close());
    dialog.addEventListener("close", () => {
        if (!dialog.open) {
            list.replaceChildren();
            selection = null;
        }
    });
    get("cancel-flags").addEventListener("click", () => confirm.close());
    for (const modal of [dialog, confirm]) modal.addEventListener("cancel", event => {
        if (busy) event.preventDefault();
    });

    async function update(body) {
        const data = await request(form.action, body);
        dialog.close();
        indicator(data);
        document.querySelectorAll("input[name=revision]").forEach(input => input.value = data.revision);
        form.action = data.dataset_url + suffix;
        get("viewer").dataset.datasetUrl = data.dataset_url;
        document.dispatchEvent(new CustomEvent("flag-revision", {detail: data}));
        return data;
    }

    form.addEventListener("reset", event => {
        event.preventDefault();
        if (!selection || restore.disabled) return;
        if (!selection.added && !selection.restored) {
            dialog.close();
            return;
        }
        const body = credentials();
        for (const item of selection.observations) if (item.archived) body.append("excluded", item.id);
        run(status, () => update(body));
    });
    form.addEventListener("submit", event => {
        event.preventDefault();
        if (!submit.disabled) run(status, () => update(new URLSearchParams(new FormData(form))));
    });
    apply.addEventListener("click", () => run(status, async () => {
        const data = submit.disabled ? selection : await update(new URLSearchParams(new FormData(form)));
        dialog.close();
        get("flag-target").textContent = `${data.source} · ${data.band} band` +
            (data.scopes > 1 ? ` · ${data.scopes} independent flag lists` : "");
        get("flag-changes").textContent = `${data.added} newly flagged · ${data.restored} restored · ${data.count} total exclusions`;
        confirm.querySelector("[role=status]").textContent = "";
        confirm.showModal();
    }));
    persist.addEventListener("click", () => {
        const message = confirm.querySelector("[role=status]");
        run(message, async () => {
            const body = credentials();
            body.set("confirm", "apply");
            message.textContent = "Saving archive flags…";
            indicator(await request(form.action + "/apply", body));
            confirm.close();
            action.textContent = "Archive flags saved.";
        });
    });

    return {exclude(id) {
        run(action, async () => {
            const body = credentials();
            body.set("selected", id);
            action.textContent = "Excluding observation…";
            await update(body);
        });
    }};
})();
