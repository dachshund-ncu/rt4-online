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
