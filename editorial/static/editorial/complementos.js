(() => {
  const dialog = document.querySelector("[data-complemento-modal]");
  if (dialog && typeof dialog.showModal === "function") {
    const area = dialog.querySelector("[data-complemento-corpo]");
    let origem;
    document.addEventListener("click", event => {
      const link = event.target.closest("[data-complemento]");
      if (!link || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      const destino = document.getElementById(link.hash.slice(1));
      const conteudo = destino?.querySelector("[data-complemento-conteudo]");
      if (!conteudo) return;
      event.preventDefault();
      area.replaceChildren(conteudo.cloneNode(true));
      origem = link;
      dialog.showModal();
    });
    dialog.addEventListener("close", () => origem?.focus());
  }

  document.querySelectorAll("[data-formset]").forEach(grupo => {
    const prefixo = grupo.dataset.formset;
    const botao = grupo.querySelector("[data-formset-adicionar]");
    const numero = grupo.querySelector(`input[name="${prefixo}-TOTAL_FORMS"]`);
    const maximo = Number(grupo.querySelector(`input[name="${prefixo}-MAX_NUM_FORMS"]`)?.value || 100);
    const modelo = grupo.querySelector("template");
    const itens = grupo.querySelector("[data-formset-itens]");
    botao.hidden = false;
    botao.addEventListener("click", () => {
      const indice = Number(numero.value);
      if (indice >= maximo) return;
      const novo = modelo.content.cloneNode(true);
      novo.querySelectorAll("[name], [id], [for], [aria-describedby]").forEach(campo => {
        for (const attr of ["name", "id", "for", "aria-describedby"]) {
          const valor = campo.getAttribute(attr);
          if (valor) campo.setAttribute(attr, valor.replace("__prefix__", String(indice)));
        }
      });
      const primeiro = novo.querySelector("select, input, textarea");
      itens.append(novo);
      document.dispatchEvent(new Event("ownpaper:editor-added"));
      numero.value = indice + 1;
      primeiro?.focus();
    });
  });
})();
