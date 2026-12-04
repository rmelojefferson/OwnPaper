document.querySelectorAll('[data-home-grupo]').forEach((grupo) => {
  const quantidade = grupo.querySelector('input[type="number"][name$="_quantidade"]');
  const lista = grupo.querySelector('[data-home-itens]');
  const modelo = grupo.querySelector('[data-home-modelo]');

  quantidade.addEventListener('input', () => {
    if (!quantidade.validity.valid) return;

    const total = quantidade.valueAsNumber;
    while (lista.children.length < total) {
      const posicao = lista.children.length;
      const cartao = modelo.content.cloneNode(true);
      cartao.querySelector('[data-home-posicao]').textContent = posicao + 1;
      cartao.querySelectorAll('[id], [name], [for], [aria-describedby]').forEach((elemento) => {
        ['id', 'name', 'for', 'aria-describedby'].forEach((atributo) => {
          const valor = elemento.getAttribute(atributo);
          if (valor?.includes('__prefix__')) elemento.setAttribute(atributo, valor.replaceAll('__prefix__', posicao));
        });
      });
      lista.append(cartao);
    }

    Array.from(lista.children).forEach((cartao, posicao) => {
      cartao.hidden = posicao >= total;
      cartao.disabled = cartao.hidden;
    });
  });
});
