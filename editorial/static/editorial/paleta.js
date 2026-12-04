(() => {
  const paleta = document.querySelector("[data-paleta]");
  if (!paleta) return;
  const painel = paleta.querySelector("[data-paleta-sugestao]");
  const amostra = painel.querySelector("[data-paleta-amostra]");
  const codigo = painel.querySelector("[data-paleta-valor]");
  const titulo = painel.querySelector("[data-paleta-titulo]");
  const formato = /^#[0-9a-f]{6}$/i;
  const campos = [...paleta.querySelectorAll("[data-paleta-campo]")].map(elemento => ({
    tipo: elemento.dataset.paletaCampo,
    padrao: elemento.dataset.paletaPadrao,
    cor: elemento.querySelector('input[type="color"]'),
    hex: elemento.querySelector("[data-paleta-hex]"),
    reserva: elemento.querySelector("output"),
    abrir: elemento.querySelector("[data-paleta-abrir]"),
    rotulo: elemento.parentElement.querySelector("label"),
  }));
  let temporizador;
  let consulta;
  let sugestao;

  function atualizarAmostra(campo) {
    campo.abrir.style.backgroundColor = campo.cor.value;
  }

  function dispensar() {
    clearTimeout(temporizador);
    consulta?.abort();
    sugestao = null;
    painel.hidden = true;
  }

  function sugerir(origem) {
    dispensar();
    const destino = campos.find(campo => campo !== origem);
    temporizador = setTimeout(async () => {
      const atual = new AbortController();
      consulta = atual;
      const url = new URL(paleta.dataset.paleta, location.origin);
      url.searchParams.set("cor", origem.cor.value);
      url.searchParams.set("alvo", destino.tipo);
      try {
        const resposta = await fetch(url, {signal: atual.signal});
        if (!resposta.ok) return;
        const {cor} = await resposta.json();
        if (atual.signal.aborted || !formato.test(cor) || cor === destino.cor.value) return;
        sugestao = {cor, destino};
        titulo.textContent = destino.tipo === "primaria" ? "Cor primária sugerida" : "Cor secundária sugerida";
        amostra.style.backgroundColor = cor;
        codigo.textContent = cor;
        painel.hidden = false;
      } catch {
        // Os seletores de cor continuam disponíveis se a sugestão falhar.
      }
    }, 180);
  }

  for (const campo of campos) {
    campo.reserva.hidden = true;
    campo.hex.value = campo.cor.value;
    campo.hex.disabled = false;
    campo.hex.hidden = false;
    campo.cor.addEventListener("input", () => {
      campo.hex.value = campo.cor.value;
      atualizarAmostra(campo);
      sugerir(campo);
    });
    campo.hex.addEventListener("input", () => {
      if (formato.test(campo.hex.value)) {
        campo.cor.value = campo.hex.value.toLowerCase();
        atualizarAmostra(campo);
        sugerir(campo);
      } else {
        dispensar();
      }
    });
  }

  painel.querySelector("[data-paleta-aplicar]").addEventListener("click", () => {
    if (!sugestao) return;
    const {cor, destino} = sugestao;
    destino.hex.value = destino.cor.value = cor;
    atualizarAmostra(destino);
    dispensar();
    destino.hex.focus();
  });
  painel.querySelector("[data-paleta-manter]").addEventListener("click", () => {
    const destino = sugestao?.destino;
    dispensar();
    destino?.hex.focus();
  });

  const seletor = document.querySelector("[data-paleta-seletor]");
  if (typeof seletor?.showModal !== "function") return;
  const restaurarPadrao = document.querySelector("[data-paleta-confirmar-padrao]");
  const botaoRestaurarPadrao = paleta.querySelector("[data-paleta-restaurar-padrao]");
  botaoRestaurarPadrao.hidden = false;
  botaoRestaurarPadrao.addEventListener("click", () => {
    restaurarPadrao.returnValue = "";
    restaurarPadrao.showModal();
  });
  restaurarPadrao.addEventListener("close", () => {
    if (restaurarPadrao.returnValue !== "restaurar") return;
    dispensar();
    for (const campo of campos) {
      campo.hex.value = campo.cor.value = campo.padrao;
      atualizarAmostra(campo);
    }
  });
  const plano = seletor.querySelector("[data-paleta-plano]");
  const cursor = seletor.querySelector("[data-paleta-cursor]");
  const matiz = seletor.querySelector("[data-paleta-matiz]");
  const previa = seletor.querySelector("[data-paleta-previa]");
  const previaHex = seletor.querySelector("[data-paleta-previa-hex]");
  const predefinidas = seletor.querySelectorAll("[data-paleta-cor]");
  const confirmar = seletor.querySelector("[data-paleta-confirmar]");
  const limitar = numero => Math.max(0, Math.min(1, numero));
  let campoAtivo, corInicial, corRascunho, ponteiro;

  function corParaHSV(hex) {
    const [r, g, b] = hex.slice(1).match(/../g).map(canal => parseInt(canal, 16) / 255);
    const v = Math.max(r, g, b);
    const delta = v - Math.min(r, g, b);
    let h = 0;
    if (delta) {
      if (v === r) h = (g - b) / delta;
      else if (v === g) h = 2 + (b - r) / delta;
      else h = 4 + (r - g) / delta;
    }
    return {h: (h * 60 + 360) % 360, s: v ? delta / v : 0, v};
  }

  function hsvParaCor({h, s, v}) {
    return "#" + [5, 3, 1].map(canal => {
      const k = (canal + h / 60) % 6;
      const valor = v - v * s * Math.max(0, Math.min(k, 4 - k, 1));
      return Math.round(valor * 255).toString(16).padStart(2, "0");
    }).join("");
  }

  function desenhar(atualizarHex = true) {
    plano.style.setProperty("--matiz", corRascunho.h);
    cursor.style.left = `${corRascunho.s * 100}%`;
    cursor.style.top = `${(1 - corRascunho.v) * 100}%`;
    const cor = hsvParaCor(corRascunho);
    if (atualizarHex) previaHex.value = cor;
    previa.style.backgroundColor = cor;
    predefinidas.forEach(botao => botao.setAttribute("aria-pressed", String(botao.dataset.paletaCor === cor)));
  }

  function escolherRascunho(cor, atualizarHex = true) {
    corRascunho = corParaHSV(cor);
    matiz.value = Math.floor(corRascunho.h);
    desenhar(atualizarHex);
  }

  for (const campo of campos) {
    atualizarAmostra(campo);
    campo.cor.hidden = true;
    campo.abrir.hidden = false;
    campo.rotulo.htmlFor = campo.abrir.id;
    campo.abrir.addEventListener("click", () => {
      campoAtivo = campo;
      corInicial = campo.cor.value;
      seletor.returnValue = "";
      escolherRascunho(corInicial);
      seletor.showModal();
    });
  }

  predefinidas.forEach(botao => {
    botao.addEventListener("click", () => escolherRascunho(botao.dataset.paletaCor));
  });
  seletor.querySelector("[data-paleta-restaurar]").addEventListener("click", () => escolherRascunho(corInicial));
  previaHex.addEventListener("input", () => {
    if (formato.test(previaHex.value)) escolherRascunho(previaHex.value, false);
  });
  previaHex.addEventListener("keydown", evento => {
    if (evento.key !== "Enter") return;
    evento.preventDefault();
    previaHex.form.requestSubmit(confirmar);
  });

  function ajustarNoPlano(evento) {
    const retangulo = plano.getBoundingClientRect();
    corRascunho.s = limitar((evento.clientX - retangulo.left) / retangulo.width);
    corRascunho.v = 1 - limitar((evento.clientY - retangulo.top) / retangulo.height);
    desenhar();
  }

  plano.addEventListener("pointerdown", evento => {
    if (evento.button !== 0 || ponteiro !== undefined) return;
    ponteiro = evento.pointerId;
    plano.setPointerCapture(ponteiro);
    ajustarNoPlano(evento);
  });
  plano.addEventListener("pointermove", evento => {
    if (ponteiro === evento.pointerId) ajustarNoPlano(evento);
  });
  plano.addEventListener("lostpointercapture", evento => {
    if (ponteiro === evento.pointerId) ponteiro = undefined;
  });
  plano.addEventListener("keydown", evento => {
    const ajuste = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1]}[evento.key];
    if (!ajuste) return;
    evento.preventDefault();
    const passo = evento.shiftKey ? .1 : .02;
    corRascunho.s = limitar(corRascunho.s + ajuste[0] * passo);
    corRascunho.v = limitar(corRascunho.v + ajuste[1] * passo);
    desenhar();
  });
  matiz.addEventListener("input", () => {
    corRascunho.h = Number(matiz.value);
    desenhar();
  });
  seletor.addEventListener("close", () => {
    ponteiro = undefined;
    const escolhida = previaHex.value.toLowerCase();
    if (seletor.returnValue !== "confirmar" || !formato.test(escolhida)) return;
    campoAtivo.hex.value = escolhida;
    if (campoAtivo.cor.value === escolhida) return;
    campoAtivo.cor.value = escolhida;
    campoAtivo.cor.dispatchEvent(new Event("input"));
  });
})();
