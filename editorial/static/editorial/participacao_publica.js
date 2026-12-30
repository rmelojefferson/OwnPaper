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

  const dialogo = document.querySelector("[data-acesso-leitor]");
  const modal = typeof dialogo?.showModal === "function" ? dialogo : null;
  const acesso = modal || document.querySelector("[data-acesso-leitor-pagina]");
  if (acesso) {
    const area = acesso.querySelector("[data-acesso-leitor-conteudo]");
    const estado = acesso.querySelector("[data-acesso-leitor-estado]");
    const titulo = acesso.querySelector("[data-acesso-leitor-titulo]");
    const titulos = { entrada: "Acesso de leitor", codigo: "Informe o código", cadastro: "Concluir cadastro" };
    let acompanhamento;
    let origem;

    function avisar(texto) {
      estado.textContent = texto;
      estado.hidden = false;
    }

    async function esperarProvedor(canal, signal) {
      const consulta = new URL(acesso.dataset.acessoLeitorProgresso, location.origin);
      consulta.searchParams.set("canal", canal);
      const expira = Date.now() + 10 * 60 * 1000;
      while (!signal.aborted && Date.now() < expira) {
        const resposta = await fetch(consulta, {signal, cache: "no-store"});
        if (!resposta.ok) throw new Error("Consulta indisponível");
        const {resultado} = await resposta.json();
        if (resultado !== "pendente") return resultado;
        await new Promise(resolve => setTimeout(resolve, 2000));
      }
      return "expirado";
    }

    function focarEtapa(trecho) {
      if (modal) titulo.textContent = titulos[trecho.dataset.acessoLeitorEtapa] || titulos.entrada;
      const foco = [...trecho.querySelectorAll('input[aria-invalid="true"], input:not([type="hidden"]), button, summary')];
      const visiveis = foco.filter(campo => campo.getClientRects().length);
      (visiveis.find(campo => campo.getAttribute("aria-invalid") === "true") || visiveis[0])?.focus();
    }

    async function continuarCadastroOuVinculo(resultado, destino, signal) {
      const caminho = resultado === "cadastro" ? acesso.dataset.acessoLeitorCadastro : acesso.dataset.acessoLeitorEntrada;
      const etapaUrl = new URL(caminho, location.origin);
      etapaUrl.searchParams.set("next", destino.pathname + destino.search + destino.hash);
      if (!modal) {
        location.assign(etapaUrl);
        return;
      }
      etapaUrl.searchParams.set("modal", "1");
      const resposta = await fetch(etapaUrl, {signal, cache: "no-store"});
      if (!resposta.ok) throw new Error("Etapa indisponível");
      const pagina = new DOMParser().parseFromString(await resposta.text(), "text/html");
      const etapa = pagina.querySelector("[data-acesso-leitor-etapa]");
      if (!etapa) throw new Error("Formulário indisponível");
      area.replaceChildren(etapa);
      estado.hidden = true;
      document.dispatchEvent(new Event("ownpaper:formularios"));
      focarEtapa(etapa);
    }

    async function autenticar(event) {
      const form = event.target;
      const url = new URL(form.action);
      if (url.origin !== location.origin) return;
      event.preventDefault();
      const largura = Math.min(500, window.screen.availWidth || 500);
      const altura = Math.min(660, window.screen.availHeight || 660);
      const esquerda = Math.round(window.screenX + (window.outerWidth - largura) / 2);
      const topo = Math.round(window.screenY + (window.outerHeight - altura) / 2);
      const janela = window.open("about:blank", "_blank",
        `popup,width=${largura},height=${altura},left=${esquerda},top=${topo}`);
      if (!janela) {
        avisar("Permita pop-ups neste site e tente novamente.");
        return;
      }
      janela.opener = null;
      janela.document.title = "Acesso de leitor";
      janela.document.body.textContent = "Abrindo a autorização…";
      acompanhamento?.abort();
      acompanhamento = new AbortController();
      const {signal} = acompanhamento;
      const dados = new FormData(form, event.submitter);
      dados.set("modal", "1");
      const solicitado = new URL(dados.get("next") || location.pathname, location.origin);
      const destino = solicitado.origin === location.origin ? solicitado : new URL(location.href);
      avisar(`Aguardando a autorização pelo ${form.dataset.oauthLeitor} na janela do navegador.`);
      try {
        const resposta = await fetch(url, {method: "POST", body: dados, signal});
        if (!resposta.ok) throw new Error("Autorização indisponível");
        const {url: endereco, canal} = await resposta.json();
        if (new URL(endereco).protocol !== "https:" || !canal) throw new Error("Autorização inválida");
        janela.location.replace(endereco);
        const resultado = await esperarProvedor(canal, signal);
        if (signal.aborted) return;
        if (resultado === "vinculo" || resultado === "cadastro") {
          await continuarCadastroOuVinculo(resultado, destino, signal);
        } else if (resultado === "sucesso") {
          if (modal) {
            const atual = new URL(location.href);
            if (destino.pathname === atual.pathname && destino.hash) atual.hash = destino.hash;
            history.replaceState(history.state, "", atual);
            location.reload();
          } else {
            location.assign(destino);
          }
        } else {
          avisar("A autorização não foi concluída. Tente novamente ou use o acesso por e-mail.");
        }
      } catch {
        janela.close();
        if (!signal.aborted) avisar("Não foi possível concluir a autorização. Tente novamente.");
      }
    }

    if (modal) {
      document.addEventListener("click", event => {
        const link = event.target.closest("[data-acesso-leitor-abre]");
        if (!link || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        if (modal.open) return;
        event.preventDefault();
        origem = link;
        const destino = new URL(link.href).searchParams.get("next") || location.pathname;
        area.querySelectorAll('input[name="next"]').forEach(campo => { campo.value = destino; });
        estado.hidden = true;
        modal.showModal();
        document.dispatchEvent(new Event("ownpaper:formularios"));
        focarEtapa(area.querySelector("[data-acesso-leitor-etapa]"));
      });
      modal.addEventListener("close", () => {
        acompanhamento?.abort();
        origem?.focus({ preventScroll: true });
      });
    }

    area.addEventListener("toggle", event => {
      if (event.target.matches(".leitor-email") && event.target.open) {
        document.dispatchEvent(new Event("ownpaper:formularios"));
      }
    }, true);

    area.addEventListener("submit", event => {
      if (event.target.matches("[data-oauth-leitor]")) {
        autenticar(event);
        return;
      }
      if (!modal || !event.target.matches("[data-codigo-leitor]")) return;
      acompanhamento?.abort();
      enviarEtapa(event, {
        parametro: "modal", seletor: "[data-acesso-leitor-etapa]", area, estado,
        concluiu: focarEtapa,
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
      valor.value = nota.value ? `Sua nota ${(Number(nota.value) / 2).toLocaleString("pt-BR")}/5` : "Selecione uma nota";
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
