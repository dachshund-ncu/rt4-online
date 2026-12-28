"use strict";

(() => {
    const find = id => document.getElementById(id);
    const config = find("avr").dataset;
    const input = find("avr-input");
    const drop = find("drop-zone");
    const status = find("status");
    const download = find("download");
    const convert = find("convert");
    const progress = document.querySelector("progress");
    const clear = find("clear");
    const pages = find("pages");
    const pageSize = 40;
    const initial = status.textContent;
    let files = [], rows = [], page = 0, active, paint;

    function render() {
        paint = null;
        const start = page * pageSize;
        const visible = rows.slice(start, start + pageSize);
        document.querySelector("#avr section").hidden = !rows.length;
        pages.hidden = rows.length <= pageSize;
        find("prev").disabled = page === 0;
        find("next").disabled = start + pageSize >= rows.length;
        pages.querySelector("span").textContent = (start + 1) + "–" + (start + visible.length) + " of " + rows.length;
        document.querySelector("tbody").replaceChildren(...visible.map(row => {
            const m = row.metadata;
            const tr = document.createElement("tr");
            tr.dataset.state = row.status;
            const state = row.error ? row.error.replace(row.filename + ": ", "") :
                (row.status === "ready" ? "Ready" : "Converted");
            const warnings = row.warnings.slice(1).join(" ");
            for (const value of [row.filename, m?.source, m?.utc.replace("T", " "),
                m && (m.rest_hz / 1e6).toFixed(5), m?.bandwidth_mhz, m?.tracking_kms,
                [state, warnings].filter(Boolean).join(" · "), row.output]) {
                tr.insertCell().textContent = value ?? "—";
            }
            return tr;
        }));
    }

    function reset() {
        active?.abort();
        active = null;
        files = [];
        rows = [];
        page = 0;
        input.value = "";
        if (download.href) URL.revokeObjectURL(download.href);
        download.removeAttribute("href");
        download.hidden = progress.hidden = find("warnings").hidden = true;
        clear.textContent = "Clear";
        clear.disabled = convert.disabled = true;
        convert.hidden = find("choose").disabled = false;
        status.textContent = initial;
        render();
    }

    // One JSON line per file, then a summary and exactly the advertised
    // number of binary bytes. Hand the attachment stream to the browser.
    async function receive(response, signal) {
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let pending = "", index = 0;
        while (true) {
            const {done, value} = await reader.read();
            if (done) throw Error("Incomplete conversion response.");
            let start = 0;
            for (let end = value.indexOf(10); end >= 0; end = value.indexOf(10, start)) {
                const event = JSON.parse(pending + decoder.decode(value.subarray(start, end)));
                pending = "";
                start = end + 1;
                if (signal.aborted) return;
                if ("total" in event) {
                    const body = new ReadableStream({
                        start(controller) { controller.enqueue(value.subarray(start)); },
                        async pull(controller) {
                            const chunk = await reader.read();
                            if (chunk.done) controller.close();
                            else controller.enqueue(chunk.value);
                        },
                        cancel() { return reader.cancel(); },
                    });
                    const blob = await new Response(body, {headers: {
                        "Content-Type": event.total === 1 ? "application/fits" : "application/zip",
                    }}).blob();
                    if (signal.aborted) return;
                    if (blob.size !== event.bytes || index !== event.total) throw Error("Incomplete download. Retry conversion.");
                    if (event.download) {
                        download.href = URL.createObjectURL(blob);
                        download.download = event.download;
                        download.textContent = event.total === 1 ? "Download FITS" : "Download ZIP";
                        download.hidden = false;
                        convert.hidden = true;
                    }
                    status.textContent = event.successful + " converted · " + event.failed + " failed" +
                        (event.total > 1 ? " · ZIP includes report.json" : "");
                    return;
                }
                rows[index++] = event;
                progress.value = index;
                status.textContent = "Converting " + index + " of " + files.length;
                if (!paint && Math.floor((index - 1) / pageSize) === page) paint = requestAnimationFrame(render);
            }
            pending += decoder.decode(value.subarray(start), {stream: true});
        }
    }

    async function run(converting) {
        const controller = active = new AbortController();
        const headers = {"X-CSRF-Token": config.csrf};
        if (converting) headers.Accept = "application/vnd.rt4.avr-stream";
        const body = new FormData();
        for (const file of files) body.append("files", file);
        status.textContent = converting ? "Uploading for conversion…" : "Inspecting " + files.length + " files…";
        convert.disabled = find("choose").disabled = true;
        clear.disabled = progress.hidden = false;
        clear.textContent = "Cancel";
        progress.max = files.length;
        progress.removeAttribute("value");
        try {
            const response = await fetch(converting ? config.convert : config.inspect,
                {method: "POST", body, headers, signal: controller.signal});
            if (!response.ok) throw Error((await response.json()).error || "Upload failed.");
            if (converting) await receive(response, controller.signal);
            else {
                const result = await response.json();
                if (controller.signal.aborted) return;
                rows = result.files;
                const valid = rows.filter(r => r.status === "ready");
                status.textContent = valid.length + " ready · " + (rows.length - valid.length) + " failed";
                const warnings = find("warnings");
                warnings.hidden = !valid.length;
                warnings.textContent = valid[0]?.warnings[0] || "";
                render();
            }
        } catch (error) {
            if (!controller.signal.aborted) status.textContent = error.message;
        } finally {
            if (controller === active) {
                active = null;
                progress.hidden = true;
                clear.textContent = "Clear";
                find("choose").disabled = false;
                convert.disabled = !rows.some(row => row.metadata);
            }
        }
    }

    function select(list) {
        const selected = Array.from(list);
        if (!selected.length || active) return;
        reset();
        if (selected.length > Number(config.limit) || selected.reduce((sum, f) => sum + f.size, 0) > Number(config.bytes)) {
            status.textContent = "Choose up to " + config.limit + " files and " + config.bytes + " bytes in total.";
            return;
        }
        files = selected;
        run(false);
    }

    find("choose").onclick = () => input.click();
    input.onchange = () => select(input.files);
    drop.ondragover = event => { event.preventDefault(); drop.classList.add("over"); };
    drop.ondragleave = () => drop.classList.remove("over");
    drop.ondrop = event => {
        event.preventDefault();
        drop.classList.remove("over");
        select(event.dataTransfer.files);
    };
    find("prev").onclick = () => { page--; render(); };
    find("next").onclick = () => { page++; render(); };
    convert.onclick = () => run(true);
    clear.onclick = () => { reset(); find("choose").focus(); };
    window.addEventListener("pagehide", reset);
})();
