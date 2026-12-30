(() => {
  const widgets = new Map();
  let api;

  function carregarAPI() {
    if (!api) {
      api = new Promise((resolve, reject) => {
        const script = document.createElement("script");
        window.ownpaperTurnstileReady = () => {
          delete window.ownpaperTurnstileReady;
          resolve(window.turnstile);
        };
        script.src = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit&onload=ownpaperTurnstileReady";
        script.addEventListener("error", erro => {
          delete window.ownpaperTurnstileReady;
          reject(erro);
        }, { once: true });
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
      if (widgets.has(elemento) || elemento.closest("details:not([open])") || !elemento.getClientRects().length) continue;
      widgets.set(elemento, null);
      carregarAPI().then(turnstile => {
        if (!elemento.isConnected || elemento.closest("details:not([open])") || !elemento.getClientRects().length) {
          widgets.delete(elemento);
          return;
        }
        widgets.set(elemento, turnstile.render(elemento, {
          sitekey: elemento.dataset.sitekey,
          action: elemento.dataset.action,
          theme: "auto",
          size: elemento.clientWidth < 300 ? "compact" : "normal",
        }));
      }).catch(() => { elemento.nextElementSibling.hidden = false; });
    }
  }

  document.addEventListener("ownpaper:formularios", atualizar);
  atualizar();
})();
