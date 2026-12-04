(() => {
  "use strict";

  function iniciarLeitura(texto) {
    const dialogo = texto.querySelector("[data-complemento-modal]");
    const tooltip = texto.querySelector("[data-complemento-tooltip]");
    const reduzirMovimento = window.matchMedia("(prefers-reduced-motion: reduce)");
    let origemModal, itemModal, destinoAoFechar, referenciaTooltip;
    let origemAncora, setaAncora, complementoVisitado;
    let destaque, fimDoDestaque;

    function destinoDoHash(hash) {
      if (!hash || !hash.startsWith("#") || hash.length === 1) return null;
      try {
        const destino = document.getElementById(decodeURIComponent(hash.slice(1)));
        return texto.contains(destino) ? destino : null;
      } catch {
        return null;
      }
    }

    function limparHash() {
      if (location.hash) history.replaceState(history.state, "", location.pathname + location.search);
    }

    function destacar(elemento) {
      if (!elemento) return;
      clearTimeout(fimDoDestaque);
      destaque?.classList.remove("trecho-destacado");
      destaque = elemento;
      destaque.classList.add("trecho-destacado");
      fimDoDestaque = setTimeout(() => destaque?.classList.remove("trecho-destacado"), 1800);
    }

    function blocoVisivel(destino) {
      const bloco = destino.closest("p, li, blockquote, h2, h3, h4, h5, figure") || destino;
      if (destino.matches("[data-ancora-editorial]") && !bloco.textContent.trim()) {
        return bloco.nextElementSibling || bloco;
      }
      return bloco;
    }

    function navegar(destino, bloco = blocoVisivel(destino)) {
      if (!destino.matches("a[href], button, [tabindex]")) destino.tabIndex = -1;
      destino.focus({ preventScroll: true });
      ocultarTooltip();
      bloco.scrollIntoView({ block: "center", behavior: reduzirMovimento.matches ? "instant" : "smooth" });
      destacar(bloco);
      limparHash();
    }

    function dadosDoMarcador(link) {
      const item = document.getElementById(link.dataset.complemento);
      return texto.contains(item) && item.matches("[data-complemento-item]") ? item : null;
    }

    function ocultarTooltip() {
      if (!tooltip) return;
      if (referenciaTooltip?.getAttribute("aria-describedby") === tooltip.id) {
        referenciaTooltip.removeAttribute("aria-describedby");
      }
      referenciaTooltip = null;
      tooltip.hidden = true;
    }

    function posicionarTooltip(x, y) {
      const margem = 12;
      const { width, height } = tooltip.getBoundingClientRect();
      const largura = document.documentElement.clientWidth;
      const altura = document.documentElement.clientHeight;
      tooltip.style.left = Math.max(margem, Math.min(x + margem, largura - width - margem)) + "px";
      tooltip.style.top = Math.max(margem, y + height + margem <= altura ? y + margem : y - height - margem) + "px";
    }

    function previa(link, ponto) {
      const item = dadosDoMarcador(link);
      const conteudo = item?.querySelector("[data-complemento-conteudo]");
      if (!tooltip || !conteudo || dialogo?.open || ponto?.pointerType === "touch") return;
      const titulo = conteudo.querySelector(".complemento-cabecalho strong")?.textContent || "";
      const corpo = conteudo.querySelector(".richtext")?.innerText || "";
      const trecho = `${titulo} ${corpo}`.trim().replace(/\s+/g, " ");
      if (!trecho) return;
      ocultarTooltip();
      referenciaTooltip = link;
      link.setAttribute("aria-describedby", tooltip.id);
      tooltip.textContent = trecho.length <= 320 ? trecho : trecho.slice(0, 320).trimEnd() + "…";
      tooltip.hidden = false;
      const rect = link.getBoundingClientRect();
      posicionarTooltip(ponto?.clientX ?? rect.left, ponto?.clientY ?? rect.bottom);
    }

    texto.querySelectorAll("[data-complemento]").forEach(link => {
      link.addEventListener("pointerenter", event => previa(link, event));
      link.addEventListener("pointermove", event => {
        if (referenciaTooltip === link) posicionarTooltip(event.clientX, event.clientY);
      });
      link.addEventListener("pointerleave", ocultarTooltip);
      link.addEventListener("focus", () => previa(link));
      link.addEventListener("blur", ocultarTooltip);
    });
    window.addEventListener("scroll", ocultarTooltip, { passive: true });
    document.addEventListener("keydown", event => {
      if (event.key === "Escape") ocultarTooltip();
    });

    if (dialogo && typeof dialogo.showModal === "function") {
      const area = dialogo.querySelector("[data-complemento-corpo]");
      const ir = dialogo.querySelector("[data-complemento-ir]");
      ir.addEventListener("click", event => {
        event.preventDefault();
        destinoAoFechar = itemModal;
        dialogo.close();
      });
      dialogo.addEventListener("click", event => {
        if (event.target !== dialogo) return;
        const rect = dialogo.getBoundingClientRect();
        if (event.clientX < rect.left || event.clientX > rect.right ||
            event.clientY < rect.top || event.clientY > rect.bottom) dialogo.close();
      });
      dialogo.addEventListener("close", () => {
        if (destinoAoFechar) {
          complementoVisitado?.querySelectorAll("[data-retorno-complemento]")
            .forEach(link => { link.hidden = false; });
          complementoVisitado = destinoAoFechar;
          const origemId = origemModal.closest("sup").id;
          complementoVisitado.querySelectorAll("[data-retorno-complemento]").forEach(link => {
            link.hidden = link.hash !== "#" + origemId;
          });
          navegar(complementoVisitado);
          destinoAoFechar = null;
        } else {
          origemModal?.focus({ preventScroll: true });
          ocultarTooltip();
        }
        area.replaceChildren();
      });

      texto.querySelectorAll("[data-complemento]").forEach(link => {
        link.addEventListener("click", event => {
          if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
          const item = dadosDoMarcador(link);
          const conteudo = item?.querySelector("[data-complemento-conteudo]");
          if (!conteudo) return;
          event.preventDefault();
          origemModal = link;
          itemModal = item;
          const copia = conteudo.cloneNode(true);
          copia.querySelectorAll("[id]").forEach(elemento => elemento.removeAttribute("id"));
          copia.querySelectorAll("[data-complemento-numero], [data-complemento-retornos]").forEach(elemento => elemento.remove());
          area.replaceChildren(copia);
          dialogo.querySelector("h2").textContent = link.getAttribute("aria-label");
          ir.hash = link.hash;
          ocultarTooltip();
          dialogo.showModal();
        });
      });
    }

    function setarRetorno(bloco, link) {
      setaAncora?.remove();
      origemAncora = link;
      setaAncora = document.createElement("a");
      setaAncora.href = "#";
      setaAncora.className = "ancora-retorno-publicacao";
      setaAncora.dataset.retornoAncora = "";
      setaAncora.setAttribute("aria-label", "Voltar ao link da âncora");
      setaAncora.textContent = "↩";
      if (bloco.matches("p, h2, h3, h4, h5, li, blockquote")) bloco.append(setaAncora);
      else bloco.after(setaAncora);
    }

    texto.addEventListener("click", event => {
      const link = event.target.closest("a[href^='#']");
      if (!link || event.defaultPrevented || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      if (link.hasAttribute("data-retorno-ancora")) {
        event.preventDefault();
        navegar(origemAncora);
        setaAncora.remove();
        setaAncora = null;
        return;
      }
      const destino = destinoDoHash(link.getAttribute("href"));
      if (!destino) return;
      if (link.hasAttribute("data-retorno-complemento")) {
        event.preventDefault();
        navegar(destino.querySelector("a") || destino);
        complementoVisitado?.querySelectorAll("[data-retorno-complemento]")
          .forEach(retorno => { retorno.hidden = false; });
        complementoVisitado = null;
      } else if (destino.closest("[data-corpo-editorial], .publicacao-resumo")) {
        event.preventDefault();
        const bloco = blocoVisivel(destino);
        setarRetorno(bloco, link);
        navegar(bloco);
      }
    });

    function destacarFragmento() {
      const destino = destinoDoHash(location.hash);
      if (destino) destacar(destino.closest("[data-complemento-item]") || blocoVisivel(destino));
    }
    window.addEventListener("hashchange", destacarFragmento);
    destacarFragmento();
  }

  const texto = document.querySelector("[data-texto-editorial]");
  if (texto) iniciarLeitura(texto);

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
