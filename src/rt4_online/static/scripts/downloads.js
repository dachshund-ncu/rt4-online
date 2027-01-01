"use strict";

function bindDownloads(selectionFor, time, signal) {
    const dialog = document.getElementById("export-dialog");
    const form = document.getElementById("export-form");
    const error = document.getElementById("export-error");
    const submit = form.querySelector("[type=submit]");
    const {format, separator, include_iso: iso} = form.elements;
    const member = form.elements.member;
    let selection;
    let request;

    document.querySelectorAll("[data-export]").forEach(button => button.addEventListener("click", () => {
        selection = selectionFor(button.dataset.export);
        if (!selection) return;
        time.reset(Boolean(selection.resolve));
        member.parentElement.hidden = !selection.labels || selection.labels.length < 2;
        member.replaceChildren(new Option("All collected curves", ""),
            ...(selection.labels ?? []).map((label, index) => new Option(label, index)));
        document.getElementById("export-iso").hidden = !selection.timeSeries;
        error.textContent = "";
        dialog.showModal();
    }, {signal}));
    format.addEventListener("change", () => { separator.disabled = format.value !== "csv"; }, {signal});
    document.getElementById("cancel-export").addEventListener("click", () => dialog.close(), {signal});
    dialog.addEventListener("close", () => request?.abort(), {signal});

    form.addEventListener("submit", async event => {
        event.preventDefault();
        if (submit.disabled) return;
        let values = selection.values;
        if (selection.resolve) {
            const span = time.read();
            if (!span) return;
            values = selection.resolve(span);
        }
        if (member.value) values = [values[Number(member.value)]];
        time.field.disabled = true;
        error.textContent = "";
        submit.disabled = true;
        const controller = new AbortController();
        request = controller;
        try {
            const response = await fetch(selection.url, {
                method: "POST",
                headers: {"Content-Type": "application/json"},
                body: JSON.stringify({
                    integration_model: selection.integrationModel,
                    format: format.value, separator: separator.value,
                    include_iso: selection.timeSeries && iso.checked, selection: values,
                }),
                signal: AbortSignal.any([signal, controller.signal]),
            });
            if (!response.ok) throw new Error((await response.json()).error.message);
            const disposition = response.headers.get("Content-Disposition") || "";
            const utf8 = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
            const plain = /filename="((?:[^"\\]|\\.)*)"|filename=([^;]+)/i.exec(disposition);
            const name = utf8 ? decodeURIComponent(utf8[1]) : (plain?.[1]?.replace(/\\(.)/g, "$1") ?? plain?.[2]);
            const blob = await response.blob();
            if (signal.aborted || controller.signal.aborted) return;
            const link = document.createElement("a");
            const url = URL.createObjectURL(blob);
            link.href = url;
            link.download = name || `rt4.${format.value}`;
            link.click();
            setTimeout(() => URL.revokeObjectURL(url), 1000);
            dialog.close();
        } catch (failure) {
            if (!signal.aborted && !controller.signal.aborted) error.textContent = failure.message;
        } finally {
            time.field.disabled = time.field.hidden;
            submit.disabled = false;
            request = null;
        }
    }, {signal});
}
