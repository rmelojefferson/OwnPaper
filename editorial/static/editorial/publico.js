(() => {
  "use strict";

  const header = document.querySelector("[data-public-header]");
  const menu = header.querySelector("#public-menu");
  const search = header.querySelector("#public-quick-search");
  const tools = header.querySelector(".public-header-tools");
  const toggles = Array.from(header.querySelectorAll(".public-toggle"));
  const shade = header.querySelector(".public-nav-shade");
  const back = menu.querySelector(".public-nav-close");
  const compact = window.matchMedia("(max-width: 760px)");

  function showPanel(id = "") {
    header.dataset.publicPanel = id;
    shade.hidden = id !== menu.id;
    toggles.forEach(button => {
      button.setAttribute("aria-expanded", String(button.getAttribute("aria-controls") === id));
    });
    if (id !== menu.id) closeSubmenus();
  }

  function closeSubmenus(except = null) {
    menu.querySelectorAll("details[open]").forEach(item => {
      if (item !== except) item.open = false;
    });
  }

  toggles.forEach(button => {
    button.hidden = false;
    button.addEventListener("click", () => {
      const id = button.getAttribute("aria-controls");
      showPanel(header.dataset.publicPanel === id ? "" : id);
      if (header.dataset.publicPanel === search.id) search.elements.q.focus();
      if (header.dataset.publicPanel === menu.id) back.focus();
    });
  });

  function closeMenu() {
    showPanel();
    toggles[0].focus();
  }
  back.addEventListener("click", closeMenu);
  shade.addEventListener("click", closeMenu);
  menu.addEventListener("click", event => {
    if (compact.matches && event.target.closest("a")?.hash) showPanel();
  });

  menu.addEventListener("toggle", event => {
    if (event.target.open) closeSubmenus(event.target);
  }, true);

  function closeOutside(event) {
    const submenu = event.target.closest(".menu-publico");
    closeSubmenus(submenu);
    if (!header.contains(event.target)) showPanel();
  }
  document.addEventListener("pointerdown", closeOutside);
  document.addEventListener("focusin", closeOutside);

  header.addEventListener("keydown", event => {
    if (event.key !== "Escape") return;
    const submenu = menu.querySelector("details[open]");
    if (submenu) {
      submenu.open = false;
      submenu.querySelector("summary").focus();
      return;
    }
    const button = toggles.find(item => item.getAttribute("aria-expanded") === "true");
    if (button && compact.matches) {
      showPanel();
      button.focus();
    }
  });

  compact.addEventListener("change", () => {
    const focus = document.activeElement;
    showPanel();
    if (compact.matches && search.contains(focus)) toggles[1].focus();
    if (compact.matches && (menu.contains(focus) || tools.contains(focus))) toggles[0].focus();
  });
  header.setAttribute("data-public-ready", "");

  const top = document.querySelector("[data-public-top]");
  const updateTop = () => { top.hidden = window.scrollY < 360; };
  window.addEventListener("scroll", updateTop, { passive: true });
  top.addEventListener("click", () => header.querySelector(".brand").focus({ preventScroll: true }));
  updateTop();

  const cookies = document.querySelector("[data-consentimento]");
  if (cookies) {
    let botaoOrigem;

    for (const link of document.querySelectorAll("[data-gerenciar-cookies]")) {
      link.addEventListener("click", evento => {
        if (evento.ctrlKey || evento.metaKey || evento.shiftKey || evento.altKey) return;
        evento.preventDefault();
        botaoOrigem = link;
        cookies.hidden = false;
        cookies.focus();
      });
    }
    cookies.addEventListener("keydown", evento => {
      if (evento.key !== "Escape") return;
      cookies.hidden = true;
      botaoOrigem?.focus({preventScroll: true});
    });
  }
})();
