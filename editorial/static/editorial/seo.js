(() => {
  "use strict";

  const form = document.querySelector("[data-sugestao-seo]");
  if (!form) return;
  const botoes = form.querySelectorAll("[data-seo-gerar]");

  async function esperarSugestao(url, status) {
    const limite = Date.now() + 7 * 60 * 1000;
    while (Date.now() < limite) {
      const resposta = await fetch(url, {cache: "no-store"});
      if (!resposta.ok) throw new Error("Consulta indisponível.");
      const pedido = await resposta.json();
      if (pedido.estado === "concluida") return pedido;
      if (pedido.estado === "falhou") throw new Error("Geração indisponível.");
      status.textContent = pedido.estado === "pendente" ? "Sugestão na fila…" : "Gerando sugestão…";
      await new Promise(resolve => setTimeout(resolve, 2000));
    }
    throw new Error("Prazo de consulta encerrado.");
  }

  for (const area of form.querySelectorAll("[data-seo-campo]")) {
    const campo = area.dataset.seoCampo;
    const entrada = form.elements[campo];
    const gerar = area.querySelector("[data-seo-gerar]");
    const previa = area.querySelector("[data-seo-previa]");
    const tituloPrevia = previa.querySelector("h2");
    const status = area.querySelector("[data-seo-status]");
    const valor = area.querySelector("[data-seo-valor]");

    gerar.addEventListener("click", async () => {
      for (const botao of botoes) botao.disabled = true;
      previa.hidden = true;
      status.textContent = "Enviando pedido…";
      const corpo = form.elements.corpo.value;
      const dados = new URLSearchParams({
        csrfmiddlewaretoken: form.elements.csrfmiddlewaretoken.value,
        publicacao: form.dataset.publicacao,
        campo,
        titulo: form.elements.titulo.value,
        resumo: form.elements.resumo.value.slice(0, 8000),
        corpo: corpo.length > 20000 ? corpo.slice(0, 12000) + " […] " + corpo.slice(-7995) : corpo,
      });
      try {
        const resposta = await fetch(form.dataset.sugestaoSeo, {method: "POST", body: dados});
        const pedido = await resposta.json();
        if (!resposta.ok) {
          status.textContent = pedido.erro || "A sugestão está indisponível.";
          return;
        }
        const resultado = await esperarSugestao(pedido.consulta, status);
        if (resultado.campo !== campo || typeof resultado.valor !== "string" || !resultado.valor.trim()) {
          throw new Error("Sugestão inválida.");
        }
        valor.textContent = resultado.valor;
        tituloPrevia.textContent = resultado.extrativa ? "Sugestão a partir da matéria" : "Sugestão gerada por IA";
        previa.hidden = false;
        status.textContent = "Sugestão pronta logo abaixo.";
      } catch {
        status.textContent = "Não foi possível gerar a sugestão. Tente novamente em instantes.";
      } finally {
        for (const botao of botoes) botao.disabled = false;
      }
    });

    area.querySelector("[data-seo-aplicar]").addEventListener("click", () => {
      entrada.value = valor.textContent;
      previa.hidden = true;
      status.textContent = "Sugestão aplicada ao campo.";
      entrada.focus();
    });
  }
})();
