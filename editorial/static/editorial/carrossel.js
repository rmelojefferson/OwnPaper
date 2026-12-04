(() => {
  "use strict";

  const carrossel = document.querySelector("[data-carrossel]");
  const controles = carrossel?.querySelector("[data-carrossel-controles]");
  if (!controles) return;
  const lista = carrossel.querySelector("[data-slides]");
  const itens = [...lista.querySelectorAll("[data-slide]")];
  const indice = controles.querySelector("[data-slide-indice]");
  const reproduzir = controles.querySelector("[data-carrossel-reproduzir]");
  const intervalo = Number(carrossel.dataset.intervalo) * 1000;
  const movimento = window.matchMedia("(prefers-reduced-motion: reduce)");
  let atual = 0;
  let timer;
  let automatico = intervalo > 0 && !movimento.matches;

  function mostrar(posicao) {
    atual = (posicao + itens.length) % itens.length;
    itens.forEach((item, i) => { item.hidden = i !== atual; });
    indice.textContent = `${atual + 1} de ${itens.length}`;
  }

  function alternar(ativo) {
    automatico = ativo;
    window.clearInterval(timer);
    lista.setAttribute("aria-live", ativo ? "off" : "polite");
    if (reproduzir) reproduzir.textContent = ativo ? "Pausar" : "Reproduzir";
    if (ativo) timer = window.setInterval(() => mostrar(atual + 1), intervalo);
  }

  controles.querySelector("[data-carrossel-anterior]").addEventListener("click", () => mostrar(atual - 1));
  controles.querySelector("[data-carrossel-proximo]").addEventListener("click", () => mostrar(atual + 1));
  reproduzir?.addEventListener("click", () => alternar(!automatico));
  carrossel.addEventListener("focusin", event => {
    if (!carrossel.contains(event.relatedTarget) && automatico) alternar(false);
  });
  carrossel.addEventListener("pointerenter", () => { if (automatico) alternar(false); });
  movimento.addEventListener("change", () => { if (movimento.matches) alternar(false); });
  mostrar(0);
  alternar(automatico);
  controles.hidden = false;
})();
