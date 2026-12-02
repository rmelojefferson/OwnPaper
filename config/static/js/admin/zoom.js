(() => {
    "use strict";

    const root = document.documentElement;
    const zoomKey = "op_admin_font_scale";
    const themeKey = "op_admin_theme";
    const levels = [80, 90, 100, 110, 125, 150, 175, 200];
    const themeClasses = ["w-theme-light", "w-theme-dark", "w-theme-system"];
    const accountTheme = themeClasses.find((name) => root.classList.contains(name)) || "w-theme-system";
    const accountColorScheme = document.querySelector('meta[name="color-scheme"]')?.content || "light dark";

    function load(key) {
        try {
            return localStorage.getItem(key);
        } catch {
            return null;
        }
    }

    function save(key, value) {
        try {
            localStorage.setItem(key, value);
        } catch {
            // The preference can still be applied to the current page.
        }
    }

    function readZoom() {
        const value = Math.round(Number(load(zoomKey)) * 100);
        return levels.includes(value) || [85, 95, 105, 115, 120].includes(value) ? value : 100;
    }

    function readTheme() {
        const value = load(themeKey);
        return ["light", "dark", "system"].includes(value) ? value : "account";
    }

    let zoom = readZoom();
    let theme = readTheme();

    function applyZoom() {
        root.dataset.opAdminZoom = String(zoom);
        if (zoom === 100) {
            root.style.removeProperty("font-size");
        } else {
            root.style.fontSize = zoom + "%";
        }
        document.querySelectorAll("[data-op-admin-zoom-value]").forEach((output) => {
            output.value = zoom + "%";
        });
        const disabled = { down: zoom === levels[0], up: zoom === levels.at(-1), reset: zoom === 100 };
        document.querySelectorAll("[data-op-admin-zoom-controls] button").forEach((button) => {
            button.disabled = disabled[button.dataset.opAdminZoom];
        });
    }

    function applyTheme() {
        const chosenClass = theme === "account" ? accountTheme : "w-theme-" + theme;
        root.classList.remove(...themeClasses);
        root.classList.add(chosenClass);
        const colorScheme = theme === "account" ? accountColorScheme : theme === "system" ? "light dark" : theme;
        document.querySelector('meta[name="color-scheme"]')?.setAttribute("content", colorScheme);
        document.querySelectorAll("[data-op-admin-theme]").forEach((select) => {
            select.value = theme;
        });
    }

    applyZoom();
    applyTheme();

    document.addEventListener("DOMContentLoaded", () => {
        applyZoom();
        applyTheme();
        document.querySelectorAll("[data-op-admin-preference]").forEach((control) => {
            control.hidden = false;
        });

        document.querySelectorAll("[data-op-admin-zoom-controls]").forEach((controls) => {
            controls.addEventListener("click", (event) => {
                const action = event.target.closest("button[data-op-admin-zoom]")?.dataset.opAdminZoom;
                if (!action) return;
                if (action === "reset") zoom = 100;
                if (action === "down") zoom = levels.findLast((level) => level < zoom) ?? zoom;
                if (action === "up") zoom = levels.find((level) => level > zoom) ?? zoom;
                save(zoomKey, (zoom / 100).toFixed(2));
                applyZoom();
            });
        });

        document.querySelectorAll("[data-op-admin-theme]").forEach((select) => {
            select.addEventListener("change", () => {
                theme = select.value;
                save(themeKey, theme);
                applyTheme();
            });
        });

        const search = document.getElementById("op-admin-search");
        if (search) {
            document.addEventListener("keydown", (event) => {
                if (event.defaultPrevented || event.altKey || event.shiftKey ||
                    !(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "k" ||
                    event.target.closest?.("input, textarea, select, [contenteditable]:not([contenteditable='false'])")) {
                    return;
                }
                event.preventDefault();
                search.focus();
                search.select();
            });
        }
    }, { once: true });

    window.addEventListener("storage", (event) => {
        if (event.key === zoomKey || event.key === null) {
            zoom = readZoom();
            applyZoom();
        }
        if (event.key === themeKey || event.key === null) {
            theme = readTheme();
            applyTheme();
        }
    });
})();
