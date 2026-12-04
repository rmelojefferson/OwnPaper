(() => {
  "use strict";

  async function enviarEtapa(event, { parametro, seletor, area, estado, concluiu }) {
    const form = event.target;
    const url = new URL(form.action);
    if (url.origin !== location.origin) return;
    event.preventDefault();
    if (form.getAttribute("aria-busy") === "true") return;
    url.searchParams.set(parametro, "1");
    const dados = new FormData(form, event.submitter);
    form.setAttribute("aria-busy", "true");
    if (event.submitter) event.submitter.disabled = true;
    estado.hidden = true;
    try {
      const resposta = await fetch(url, { method: "POST", body: dados });
      if (!resposta.ok) throw new Error("Etapa indisponível");
      const pagina = new DOMParser().parseFromString(await resposta.text(), "text/html");
      const trecho = pagina.querySelector(seletor);
      if (!trecho) {
        if (resposta.redirected) {
          const destino = new URL(resposta.url);
          const retorno = dados.get("next");
          if (retorno) {
            const solicitado = new URL(retorno, location.origin);
            if (solicitado.origin === destino.origin && solicitado.pathname === destino.pathname) {
              destino.hash = solicitado.hash;
            }
          }
          if (destino.origin === location.origin && destino.pathname === location.pathname && destino.search === location.search) {
            // Um fragmento na mesma página precisa recarregar a matéria com a sessão nova.
            history.replaceState(history.state, "", destino);
            location.reload();
          } else {
            location.assign(destino);
          }
          return;
        }
        throw new Error("Etapa não encontrada");
      }
      area.replaceChildren(trecho);
      concluiu(trecho);
      document.dispatchEvent(new Event("ownpaper:formularios"));
    } catch {
      estado.textContent = "Não foi possível carregar esta etapa. Tente novamente.";
      estado.hidden = false;
    } finally {
      form.removeAttribute("aria-busy");
      if (event.submitter) event.submitter.disabled = false;
    }
  }

  const modal = document.querySelector("[data-acesso-leitor]");
  if (modal && typeof modal.showModal === "function") {
    const area = modal.querySelector("[data-acesso-leitor-conteudo]");
    const estado = modal.querySelector("[data-acesso-leitor-estado]");
    let origem;
    document.addEventListener("click", event => {
      const link = event.target.closest("[data-acesso-leitor-abre]");
      if (!link || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      if (modal.open) return;
      event.preventDefault();
      origem = link;
      const destino = new URL(link.href).searchParams.get("next") || location.pathname;
      area.querySelectorAll('input[name="next"]').forEach(campo => { campo.value = destino; });
      modal.showModal();
      document.dispatchEvent(new Event("ownpaper:formularios"));
      area.querySelector("input:not([type=hidden])")?.focus();
    });
    modal.addEventListener("close", () => origem?.focus({ preventScroll: true }));
    area.addEventListener("submit", event => {
      if (!event.target.matches("[data-codigo-leitor]")) return;
      enviarEtapa(event, {
        parametro: "modal", seletor: "[data-acesso-leitor-etapa]", area, estado,
        concluiu: trecho => trecho.querySelector("input:not([type=hidden])")?.focus(),
      });
    });
  }

  const quiz = document.querySelector("[data-quiz-publicacao]");
  if (quiz) {
    const area = quiz.querySelector("[data-quiz-publicacao-etapa]");
    const estado = quiz.querySelector("[data-quiz-estado]");
    area.addEventListener("submit", event => {
      if (!event.target.matches("[data-quiz-form]")) return;
      enviarEtapa(event, {
        parametro: "na_publicacao", seletor: "[data-quiz-etapa]", area, estado,
        concluiu(trecho) {
          const resultado = trecho.querySelector("[data-quiz-resultado]");
          const foco = trecho.querySelector("[data-quiz-foco]");
          foco?.focus();
          if (resultado && typeof resultado.showModal === "function") resultado.showModal();
        },
      });
    });
  }

  const editor = document.querySelector("[data-comentario-editor]");
  if (editor) {
    const campo = editor.querySelector("textarea");
    const resposta = editor.querySelector("select[name='resposta_a']");
    const chave = "ownpaper.comentario.rascunho:" + location.pathname;
    try {
      const [rascunho, comentario] = JSON.parse(sessionStorage.getItem(chave) || '["", ""]');
      if (!campo.value) campo.value = rascunho;
      if (resposta?.querySelector(`option[value="${CSS.escape(comentario)}"]`)) resposta.value = comentario;
      if (resposta) sessionStorage.removeItem(chave);
    } catch { /* A leitura e o formulário continuam disponíveis. */ }

    let comentario = "";
    function guardar() {
      try { sessionStorage.setItem(chave, JSON.stringify([campo.value, comentario])); } catch { /* Sem armazenamento local. */ }
    }
    if (!resposta) campo.addEventListener("input", guardar);
    document.querySelectorAll("[data-responder-comentario]").forEach(botao => {
      const id = botao.dataset.responderComentario;
      if (resposta && !resposta.querySelector(`option[value="${CSS.escape(id)}"]`)) return;
      botao.hidden = false;
      botao.addEventListener("click", () => {
        comentario = id;
        if (resposta) resposta.value = id;
        else guardar();
        campo.focus();
      });
    });
  }

  const avaliacao = document.querySelector("[data-avaliacao-form]");
  if (avaliacao) {
    const nota = avaliacao.querySelector("select");
    const grupo = avaliacao.querySelector("[data-avaliacao-estrelas]");
    const valor = avaliacao.querySelector("[data-avaliacao-valor]");
    const estrelas = [...grupo.querySelectorAll("[data-estrela]")];
    function preencher(numero) {
      estrelas.forEach((estrela, i) => {
        const preenchimento = Math.min(100, Math.max(0, (numero - i * 2) * 50));
        estrela.style.setProperty("--preenchimento-estrela", preenchimento + "%");
      });
    }
    function mostrarNota() {
      preencher(Number(nota.value));
      if (nota.value) valor.value = (Number(nota.value) / 2).toLocaleString("pt-BR") + "/5";
    }
    estrelas.forEach(estrela => estrela.addEventListener("click", event => {
      const reta = estrela.getBoundingClientRect();
      const meia = event.detail > 0 && event.clientX - reta.left < reta.width / 2;
      nota.value = String(Math.max(2, Number(estrela.dataset.estrela) * 2 - Number(meia)));
      mostrarNota();
    }));
    nota.addEventListener("change", mostrarNota);
    avaliacao.querySelector("[data-avaliacao-campo]").classList.add("public-visualmente-oculto");
    grupo.hidden = false;
    mostrarNota();
  }
})();
