(() => {
  "use strict";

  document.addEventListener("click", event => {
    const campo = event.target.closest?.('input:is([type="date"], [type="datetime-local"], [type="month"], [type="week"], [type="time"])');
    if (!campo || campo.readOnly || campo.matches(":disabled") || typeof campo.showPicker !== "function") return;
    try {
      campo.focus({ preventScroll: true });
      campo.showPicker();
      event.preventDefault();
    } catch {
      // O seletor nativo e a edição pelo teclado continuam disponíveis.
    }
  });

  const root = document.documentElement;
  const themeColor = document.querySelector('meta[name="theme-color"]');
  const lightColor = themeColor?.content;
  const themeKey = root.hasAttribute("data-site-publico") ? "ownpaper.site.appearance.v1" : "ownpaper.appearance.v1";
  const zoomKey = "ownpaper.painel.readingZoom";
  const system = window.matchMedia("(prefers-color-scheme: dark)");
  const defaultZoom = 100;
  const levels = [80, 90, defaultZoom, 110, 125, 150, 175, 200];
  const get = key => {
    try { return localStorage.getItem(key); } catch { return null; }
  };
  const set = (key, value) => {
    try { localStorage.setItem(key, value); } catch { /* Keep the preference in this page. */ }
  };
  const defaultTheme = { claro: "light", escuro: "dark" }[root.dataset.temaPadrao] || "system";
  const validTheme = value => ["light", "dark"].includes(value) ? value : defaultTheme;
  const validZoom = value => levels.includes(Number(value)) ? Number(value) : defaultZoom;
  let preference = validTheme(get(themeKey));
  let zoom = validZoom(get(zoomKey));

  function apply() {
    const theme = preference === "system" ? (system.matches ? "dark" : "light") : preference;
    root.dataset.theme = theme;
    if (root.hasAttribute("data-reading-enabled")) root.dataset.readingZoom = String(zoom);
    if (themeColor) themeColor.content = theme === "dark" ? themeColor.dataset.temaEscuro : lightColor;
    document.querySelectorAll("[data-theme-toggle]").forEach(button => {
      button.setAttribute("aria-pressed", String(theme === "dark"));
      button.title = theme === "dark" ? "Ativar tema claro" : "Ativar tema escuro";
      const label = theme === "dark" ? "Tema claro" : "Tema escuro";
      button.setAttribute("aria-label", label);
    });
    document.querySelectorAll("[data-zoom-value]").forEach(element => { element.value = zoom + "%"; });
    document.querySelectorAll("[data-zoom=decrease]").forEach(element => { element.disabled = zoom === levels[0]; });
    document.querySelectorAll("[data-zoom=increase]").forEach(element => { element.disabled = zoom === levels.at(-1); });
  }

  function initializeSidebar() {
    const sidebar = document.querySelector("[data-sidebar]");
    if (!sidebar) return;
    const toggle = sidebar.querySelector("[data-sidebar-toggle]");
    const compact = window.matchMedia("(max-width: 760px)");

    function setOpen(open) {
      sidebar.toggleAttribute("data-menu-open", open);
      toggle.setAttribute("aria-expanded", String(open));
    }

    toggle.addEventListener("click", () => setOpen(!sidebar.hasAttribute("data-menu-open")));
    sidebar.addEventListener("keydown", event => {
      if (event.key === "Escape" && sidebar.hasAttribute("data-menu-open")) {
        event.preventDefault();
        setOpen(false);
        toggle.focus();
      }
    });
    document.addEventListener("focusin", event => {
      if (!sidebar.contains(event.target)) setOpen(false);
    });
    document.addEventListener("pointerdown", event => {
      if (!sidebar.contains(event.target)) setOpen(false);
    });
    compact.addEventListener("change", () => {
      const focusWasInMenu = sidebar.querySelector("nav").contains(document.activeElement);
      setOpen(false);
      if (compact.matches && focusWasInMenu) toggle.focus();
    });
    sidebar.setAttribute("data-menu-ready", "");
    toggle.hidden = false;
  }

  apply();
  document.addEventListener("DOMContentLoaded", () => {
    initializeSidebar();
    document.querySelectorAll("[data-interface-controls]").forEach(element => { element.hidden = false; });
    document.querySelectorAll("[data-theme-toggle]").forEach(button => {
      button.hidden = false;
      button.addEventListener("click", () => {
        preference = root.dataset.theme === "dark" ? "light" : "dark";
        set(themeKey, preference);
        apply();
      });
    });
    document.querySelectorAll("[data-zoom]").forEach(button => button.addEventListener("click", () => {
      const index = levels.indexOf(zoom);
      const action = button.dataset.zoom;
      if (action === "reset") zoom = defaultZoom;
      if (action === "increase") zoom = levels[Math.min(levels.length - 1, index + 1)];
      if (action === "decrease") zoom = levels[Math.max(0, index - 1)];
      set(zoomKey, String(zoom));
      apply();
    }));
    apply();
  }, { once: true });
  system.addEventListener("change", apply);
  window.addEventListener("storage", event => {
    if (event.key === themeKey || event.key === null) preference = validTheme(get(themeKey));
    if (event.key === zoomKey || event.key === null) zoom = validZoom(get(zoomKey));
    apply();
  });
})();
