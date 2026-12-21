"use strict";

(() => {
    const key = "rt4-viewer-theme";
    const root = document.documentElement;
    const shellTheme = window.frameElement?.ownerDocument.documentElement.dataset.theme;
    if (shellTheme) {
        // Lazy mounts inherit the live setting even when storage is disabled.
        root.dataset.theme = shellTheme;
        return;
    }
    try {
        const legacy = localStorage.getItem("ssddr-appearance");
        const saved = localStorage.getItem(key) ?? legacy;
        if (saved === "light") root.dataset.theme = saved;
        if (legacy !== null) {
            localStorage.setItem(key, root.dataset.theme);
            localStorage.removeItem("ssddr-appearance");
        }
    } catch { /* Storage is optional. */ }

    function apply(theme) {
        const select = document.getElementById("theme-select");
        if (select) select.value = theme;
        function repaint(doc) {
            if (!doc?.documentElement || doc.documentElement.dataset.theme === theme) return;
            doc.documentElement.dataset.theme = theme;
            doc.dispatchEvent(new Event("viewer-theme"));
        }
        repaint(document);
        for (const frame of document.querySelectorAll(".integrated > iframe[src]")) repaint(frame.contentDocument);
    }

    document.addEventListener("DOMContentLoaded", () => {
        const select = document.getElementById("theme-select");
        if (!select) return;
        select.value = root.dataset.theme;
        select.addEventListener("change", () => {
            apply(select.value);
            try { localStorage.setItem(key, select.value); } catch { /* Storage is optional. */ }
        });
    });
    window.addEventListener("storage", event => {
        if (event.key === key) apply(event.newValue === "light" ? "light" : "dark");
    });
})();
