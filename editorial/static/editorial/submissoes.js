for (const botao of document.querySelectorAll("[data-abrir-ficha]")) {
  const ficha = document.getElementById(botao.dataset.abrirFicha);
  if (!ficha?.showModal) continue;
  botao.addEventListener("click", () => ficha.showModal());
  ficha.addEventListener("close", () => botao.focus());
}

const modalImagem = document.querySelector("[data-modal-imagem]");
if (modalImagem?.showModal) {
  const titulo = modalImagem.querySelector("[data-titulo-imagem]");
  const imagem = modalImagem.querySelector("[data-conteudo-imagem]");
  const status = modalImagem.querySelector("[data-status-imagem]");
  const original = modalImagem.querySelector("[data-imagem-original]");
  const arquivo = modalImagem.querySelector('input[name="arquivo"]');
  let origem;

  imagem.addEventListener("load", () => {
    if (modalImagem.open) {
      imagem.hidden = false;
      status.textContent = "";
    }
  });
  imagem.addEventListener("error", () => {
    if (modalImagem.open) status.textContent = "A prévia está indisponível. Abra a imagem original para consultá-la.";
  });
  modalImagem.addEventListener("close", () => origem?.focus());
  for (const link of document.querySelectorAll("[data-previa-imagem]")) {
    link.addEventListener("click", evento => {
      if (evento.ctrlKey || evento.metaKey || evento.shiftKey || evento.altKey) return;
      evento.preventDefault();
      origem = link;
      const url = new URL(link.href);
      url.searchParams.set("imagem", "1");
      original.href = url;
      url.searchParams.set("imagem", "compacta");
      titulo.textContent = link.dataset.imagemTitulo;
      imagem.alt = link.dataset.imagemTitulo;
      imagem.hidden = true;
      status.textContent = "Carregando prévia…";
      if (arquivo) arquivo.value = link.dataset.previaImagem;
      modalImagem.showModal();
      imagem.src = url;
    });
  }
}

for (const input of document.querySelectorAll('input[type="file"][data-limite-arquivo]')) {
  const limiteArquivo = Number(input.dataset.limiteArquivo);
  const limiteTotal = Number(input.dataset.limiteTotal) || limiteArquivo;
  const limiteQuantidade = Number(input.dataset.limiteQuantidade) || 1;
  const emMB = bytes => bytes / (1024 * 1024);
  const aviso = document.createElement("div");
  aviso.setAttribute("role", "status");
  input.after(aviso);

  const lista = document.createElement("ul");
  lista.hidden = true;
  const podeManterArquivos = typeof DataTransfer === "function";
  if (input.multiple && podeManterArquivos) aviso.after(lista);
  let selecionados = Array.from(input.files);

  function atualizarSelecao(arquivos) {
    const transferencia = new DataTransfer();
    for (const arquivo of arquivos) transferencia.items.add(arquivo);
    input.files = transferencia.files;
    selecionados = arquivos;
    if (!input.multiple) return;

    lista.replaceChildren();
    lista.hidden = arquivos.length === 0;
    for (const arquivo of arquivos) {
      const item = document.createElement("li");
      const remover = document.createElement("button");
      remover.className = "button small";
      remover.type = "button";
      remover.textContent = "Remover";
      remover.setAttribute("aria-label", `Remover ${arquivo.name}`);
      remover.addEventListener("click", () => {
        atualizarSelecao(selecionados.filter(selecionado => selecionado !== arquivo));
        aviso.textContent = "";
        aviso.classList.remove("errorlist");
        input.focus();
      });
      item.append(`${arquivo.name} `, remover);
      lista.append(item);
    }
  }

  input.addEventListener("change", () => {
    const aceitos = input.multiple && podeManterArquivos ? [...selecionados] : [];
    const recusas = [];
    let total = aceitos.reduce((soma, arquivo) => soma + arquivo.size, 0);
    for (const arquivo of input.files) {
      if (aceitos.some(item => item.name === arquivo.name && item.size === arquivo.size && item.lastModified === arquivo.lastModified)) continue;
      if (arquivo.size > limiteArquivo) {
        recusas.push(`“${arquivo.name}” excede ${emMB(limiteArquivo)} MB por arquivo.`);
      } else if (aceitos.length >= limiteQuantidade) {
        recusas.push(`“${arquivo.name}” excede o limite de ${limiteQuantidade} arquivos.`);
      } else if (total + arquivo.size > limiteTotal) {
        recusas.push(`“${arquivo.name}” excede o limite de ${emMB(limiteTotal)} MB no conjunto.`);
      } else {
        aceitos.push(arquivo);
        total += arquivo.size;
      }
    }
    if (podeManterArquivos) {
      atualizarSelecao(!input.multiple && recusas.length ? selecionados : aceitos);
    } else {
      input.setCustomValidity(recusas[0] || "");
    }
    aviso.textContent = recusas.join(" ");
    aviso.classList.toggle("errorlist", recusas.length > 0);
  });
}

for (const form of document.querySelectorAll("form[data-progresso-envio]")) {
  const status = form.querySelector("[data-andamento]");
  const botao = form.querySelector('button[type="submit"]');
  form.addEventListener("submit", evento => {
    if (botao.getAttribute("aria-disabled") === "true") {
      evento.preventDefault();
      return;
    }
    botao.setAttribute("aria-disabled", "true");
    status.textContent = status.dataset.andamento;
  });
  window.addEventListener("pageshow", evento => {
    if (evento.persisted) {
      botao.removeAttribute("aria-disabled");
      status.textContent = "";
    }
  });
}

const busca = document.querySelector("[data-busca-coautores]");
if (busca) {
  const consulta = busca.querySelector('input[type="search"]');
  const botao = busca.querySelector("button");
  const status = busca.querySelector("[data-busca-status]");
  const resultados = busca.querySelector("[data-busca-resultados]");
  const coautores = busca.closest("form").elements.coautores;
  busca.hidden = false;

  async function buscar() {
    if (botao.disabled) return;
    resultados.replaceChildren();
    const termo = consulta.value.trim();
    if (termo.length < 3) {
      status.textContent = "Digite ao menos três caracteres do nome de usuário ou seis dígitos do ORCID.";
      return;
    }
    const url = new URL(busca.dataset.buscaCoautores, location.href);
    url.searchParams.set("q", termo);
    botao.disabled = true;
    status.textContent = "Buscando contas de leitor…";
    try {
      const resposta = await fetch(url, {headers: {Accept: "application/json"}, cache: "no-store"});
      const dados = await resposta.json();
      if (!resposta.ok) throw new Error(dados.erro);
      status.textContent = dados.contas.length ? "Selecione uma conta para adicionar à proposta." : "Nenhuma conta encontrada.";
      for (const conta of dados.contas) {
        const opcao = document.createElement("button");
        opcao.type = "button";
        opcao.className = "button";
        opcao.textContent = `Adicionar @${conta}`;
        opcao.addEventListener("click", () => {
          const nomes = coautores.value.split(",").map(nome => nome.trim().replace(/^@/, "").toLowerCase()).filter(Boolean);
          if (nomes.includes(conta.toLowerCase())) {
            status.textContent = `@${conta} já consta na proposta.`;
          } else if (nomes.length >= 10) {
            status.textContent = "A proposta permite até 10 coautores.";
          } else {
            coautores.value = [...nomes, conta].map(nome => `@${nome}`).join(", ");
            status.textContent = `@${conta} adicionado à proposta.`;
          }
        });
        resultados.append(opcao);
      }
    } catch (erro) {
      status.textContent = erro instanceof SyntaxError ? "Não foi possível consultar as contas de leitor." : erro.message;
    } finally {
      botao.disabled = false;
    }
  }
  botao.addEventListener("click", buscar);
  consulta.addEventListener("keydown", evento => {
    if (evento.key === "Enter") {
      evento.preventDefault();
      buscar();
    }
  });
}
