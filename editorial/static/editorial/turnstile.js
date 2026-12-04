(() => {
  const widgets = new Map();
  let api;

  function carregarAPI() {
    if (!api) {
      api = new Promise((resolve, reject) => {
        const script = document.createElement("script");
        script.src = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
        script.addEventListener("load", () => window.turnstile.ready(() => resolve(window.turnstile)), { once: true });
        script.addEventListener("error", reject, { once: true });
        document.head.append(script);
      });
    }
    return api;
  }

  function atualizar() {
    for (const [elemento, id] of widgets) {
      if (!elemento.isConnected) {
        if (id !== null) window.turnstile.remove(id);
        widgets.delete(elemento);
      }
    }
    for (const elemento of document.querySelectorAll("[data-turnstile]")) {
      if (widgets.has(elemento) || !elemento.getClientRects().length) continue;
      widgets.set(elemento, null);
      carregarAPI().then(turnstile => {
        if (!elemento.isConnected) return;
        widgets.set(elemento, turnstile.render(elemento, {
          sitekey: elemento.dataset.sitekey,
          action: elemento.dataset.action,
          theme: "auto",
          size: "flexible",
        }));
      }).catch(() => { elemento.nextElementSibling.hidden = false; });
    }
  }

  document.addEventListener("ownpaper:formularios", atualizar);
  atualizar();
})();
