(() => {
    "use strict";

    const url = document.currentScript.dataset.iconUrl;
    const container = document.querySelector("[data-sprite]");
    const revisionKey = "wagtail:spriteRevision";
    const dataKey = "wagtail:spriteData";
    const svgType = "image/svg+xml";

    function render(markup) {
        const svg = new DOMParser().parseFromString(markup, svgType).documentElement;
        if (svg.namespaceURI !== "http://www.w3.org/2000/svg" || svg.localName !== "svg" ||
            svg.children.length !== 1 || svg.firstElementChild.localName !== "defs") {
            return false;
        }
        container.replaceChildren(document.importNode(svg, true));
        return true;
    }

    function loadCachedSprite() {
        try {
            if (localStorage.getItem(revisionKey) === url && render(localStorage.getItem(dataKey) || "")) {
                return true;
            }
            localStorage.removeItem(revisionKey);
            localStorage.removeItem(dataKey);
        } catch {
            // Icons can still load when the browser blocks local storage.
        }
        return false;
    }

    function cacheSprite(markup) {
        try {
            localStorage.setItem(dataKey, markup);
            localStorage.setItem(revisionKey, url);
        } catch {
            // The icons have already been rendered.
        }
    }

    if (loadCachedSprite()) {
        return;
    }

    fetch(url, { redirect: "error" }).then(async (response) => {
        const contentType = (response.headers.get("Content-Type") || "").split(";", 1)[0].trim();
        if (!response.ok || contentType !== svgType) {
            throw new Error("Invalid icon sprite response");
        }
        const markup = await response.text();
        if (!render(markup)) {
            throw new Error("Invalid icon sprite markup");
        }
        cacheSprite(markup);
    }).catch((error) => console.error("Unable to load Wagtail icons", error));
})();
