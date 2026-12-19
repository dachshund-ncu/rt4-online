"use strict";

(() => {
    const nav = document.getElementById("applications");
    const catalogue = document.getElementById("catalogue-view");
    const viewer = document.getElementById("viewer-frame");
    const reducer = document.getElementById("ssddr-frame");
    const error = document.getElementById("catalogue-error");
    const views = {archive: catalogue, viewer, ssddr: reducer};
    let refreshing;

    async function refresh() {
        refreshing?.abort();
        const controller = refreshing = new AbortController();
        const previous = catalogue.querySelector("#archive");
        previous.inert = true;
        error.hidden = true;
        try {
            const response = await fetch(catalogue.dataset.url, {signal: controller.signal});
            const doc = new DOMParser().parseFromString(await response.text(), "text/html");
            const next = doc.getElementById("archive");
            if (!response.ok || !next) throw new Error();
            if (controller.signal.aborted) return;
            const form = next.querySelector("#archive-form");
            if (form) {
                next.querySelector("#archive-search").value = previous.querySelector("#archive-search")?.value || "";
                form.elements.dataset_id.value = previous.querySelector("[name=dataset_id]")?.value || "";
                // Do not silently adopt a different browser tab's workspace revision.
                const revision = viewer.contentDocument.querySelector("[name=revision]");
                if (revision) form.elements.revision.value = revision.value;
            }
            previous.replaceWith(next);
            bindCatalogue(next);
        } catch {
            if (!controller.signal.aborted) error.hidden = false;
        }
    }

    function navigate() {
        const name = location.hash.slice(1);
        const current = Object.hasOwn(views, name) ? views[name] : catalogue;
        if (current === catalogue && (catalogue.inert || !error.hidden)) refresh();
        for (const [key, view] of Object.entries(views)) {
            const link = nav.querySelector(`[href="#${key}"]`);
            view.inert = view !== current;
            if (view === current) {
                link.setAttribute("aria-current", "page");
                document.title = link.textContent + " · RT4";
                if (view !== catalogue && !view.src) view.src = view.dataset.url;
            } else link.removeAttribute("aria-current");
        }
    }

    document.addEventListener("archive-opened", event => {
        // Only a successful replacement navigates the mounted viewer.
        if (viewer.src) viewer.contentWindow.location.replace(event.detail);
        else viewer.src = event.detail;
        location.hash = "viewer";
    });
    nav.querySelector('[href="#archive"]').addEventListener("click", () => {
        if (!catalogue.inert) refresh();
    });
    window.addEventListener("hashchange", navigate);
    navigate();
})();
