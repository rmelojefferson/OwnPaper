(() => {
  const fechar = document.querySelector("[data-fechar-oauth]");
  fechar.hidden = false;
  fechar.addEventListener("click", () => window.close());
  window.close();
})();
