(() => {
  "use strict";

  const artigo = document.querySelector("[data-leitura-publica]");
  if (!artigo) return;
  const botoes = artigo.querySelector(".publicacao-zoom");
  const copiar = artigo.querySelector("[data-copiar-link]");
  const estado = artigo.querySelector("[data-link-status]");
  const linkAlternativo = artigo.querySelector("[data-link-alternativo]");
  const niveis = [.8, .9, 1, 1.1, 1.2, 1.3, 1.4, 1.5];
  const chave = "ownpaper.publicacao.fonte";
  const padrao = niveis.indexOf(1);
  let nivel = padrao;
  try {
    const salvo = niveis.indexOf(Number(localStorage.getItem(chave)));
    if (salvo >= 0) nivel = salvo;
  } catch { /* O tamanho da leitura continua disponível nesta página. */ }

  const flutuantes = botoes.cloneNode(true);
  flutuantes.classList.add("publicacao-zoom-flutuante");
  flutuantes.setAttribute("aria-label", "Tamanho do texto durante a leitura");
  artigo.append(flutuantes);
  const largo = window.matchMedia("(min-width: 1160px)");
  function mostrarZoomFlutuante() {
    flutuantes.hidden = !largo.matches || botoes.getBoundingClientRect().bottom > 0 ||
      artigo.getBoundingClientRect().bottom < 140;
  }
  window.addEventListener("scroll", mostrarZoomFlutuante, { passive: true });
  largo.addEventListener("change", mostrarZoomFlutuante);

  function aplicarFonte() {
    artigo.style.setProperty("--escala-publicacao", niveis[nivel]);
    [botoes, flutuantes].forEach(grupo => {
      grupo.querySelector('[data-fonte="diminuir"]').disabled = nivel === 0;
      grupo.querySelector('[data-fonte="aumentar"]').disabled = nivel === niveis.length - 1;
    });
  }
  artigo.addEventListener("click", event => {
    const acao = event.target.closest("[data-fonte]")?.dataset.fonte;
    if (!acao) return;
    if (acao === "diminuir") nivel = Math.max(0, nivel - 1);
    if (acao === "aumentar") nivel = Math.min(niveis.length - 1, nivel + 1);
    if (acao === "restaurar") nivel = padrao;
    aplicarFonte();
    try { localStorage.setItem(chave, String(niveis[nivel])); } catch { /* Preferência local indisponível. */ }
  });
  aplicarFonte();
  botoes.hidden = false;
  mostrarZoomFlutuante();
  copiar.hidden = false;
  copiar.addEventListener("click", async () => {
    estado.hidden = false;
    try {
      await navigator.clipboard.writeText(copiar.dataset.url);
      estado.textContent = "Link copiado.";
      linkAlternativo.hidden = true;
    } catch {
      estado.textContent = "Selecione e copie o link.";
      linkAlternativo.hidden = false;
      linkAlternativo.select();
    }
  });
})();
