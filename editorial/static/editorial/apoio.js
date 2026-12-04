const blocoPix = document.querySelector('[data-pix]');
if (blocoPix && navigator.clipboard) {
  const botao = blocoPix.querySelector('[data-pix-copiar]');
  const chave = blocoPix.querySelector('#pix-chave');
  const status = blocoPix.querySelector('[role="status"]');
  botao.hidden = false;
  botao.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(chave.value);
      status.textContent = 'Chave copiada.';
    } catch {
      chave.focus();
      chave.select();
      status.textContent = 'Chave selecionada para copiar.';
    }
  });
}
