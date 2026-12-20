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

    function showReplacement() {
        if (viewer.src) viewer.contentWindow.location.replace(viewer.dataset.url);
        else viewer.src = viewer.dataset.url;
        location.hash = "viewer";
    }
    document.addEventListener("archive-imported", refresh);
    document.addEventListener("archive-opened", showReplacement);
    reducer.addEventListener("product-opened", showReplacement);
    const imports = document.getElementById("archive-import");
    if (imports) {
        reducer.archiveCredentials = () => imports.dataset.csrf;
        reducer.addEventListener("products-staged", event => {
            location.hash = "archive";
            navigate();
            imports.dispatchEvent(new CustomEvent("review-staged", {detail: event.detail}));
        });
    }
    reducer.viewerCredentials = () => {
        // Before the first viewer visit the landing page owns the expected revision.
        if (!viewer.src) return {csrf: viewer.dataset.csrf, revision: viewer.dataset.revision};
        const doc = viewer.contentDocument;
        const csrf = doc.querySelector("[name=csrf]");
        const revision = doc.querySelector("[name=revision]");
        if (!csrf || !revision) throw new Error("Wait for the viewer to finish loading.");
        return {csrf: csrf.value, revision: revision.value};
    };
    nav.querySelector('[href="#archive"]').addEventListener("click", () => {
        if (!catalogue.inert) refresh();
    });
    window.addEventListener("hashchange", navigate);
    navigate();
})();
