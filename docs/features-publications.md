# Publicações, notas e referências

Uma publicação tem endereço próprio e versões editoriais. A versão em trabalho pode evoluir enquanto uma versão anterior continua pública. O editor oferece texto rico, listas, tabelas e modo HTML. Os fragmentos HTML passam pela sanitização ao salvar.

- **Identidade editorial** inclui título, subtítulo, resumo, autor, coautores, categoria, tags e palavras-chave separadas por vírgulas.
- **Datas** registram a primeira publicação e a última atualização que foi para o ar. A primeira data é preservada. Use a publicação imediata para o dia atual e o agendamento para publicar depois. Datas históricas de importações são preservadas.
- **Complementos** incluem notas, referências e créditos no texto e no resumo. Cadastre o item, selecione o trecho e use o botão do tipo correspondente na barra do editor. A leitura permite abrir o complemento e voltar ao trecho.
- **Mídia** inclui capa e anexos da biblioteca. A exibição pública depende da aprovação e do vínculo com conteúdo público.
- **Participação** pode incluir comentários, avaliação e quiz conforme a versão e as configurações da instalação.

## Sugestões para buscadores

Uma instalação pode configurar seu Ollama em `OWNPAPER_SEO_OLLAMA_URL` e escolher o modelo com `OWNPAPER_SEO_OLLAMA_MODELO`. O padrão é `qwen2.5:0.5b`. No editor, **Gerar sugestão por IA** fica junto de cada campo compatível. A geração usa o resumo e trechos do início e do fim do corpo. O sistema confere as palavras-chave e os números sugeridos contra a matéria e pode mostrar um trecho dela para revisão. Uma geração roda por vez. A equipe pode continuar editando e revisar antes de aplicar e salvar. Os pedidos expiram em dez minutos. [Qwen2.5 no Ollama](https://ollama.com/library/qwen2.5)

No Compose nativo, defina `OWNPAPER_SEO_OLLAMA_URL=http://ollama:11434`, suba os serviços `ollama`, `sugestoes_seo` e `web` com o perfil `seo` e execute `docker compose -f compose.native.yaml --profile seo exec ollama ollama pull qwen2.5:0.5b`. O serviço Ollama fica acessível na rede do Compose. Em uma instalação sem Compose, execute `python manage.py processar_sugestoes_seo --continuo` para consumir a fila.

## Exportar PDF

A versão publicada pode ser exportada em PDF, com conteúdo editorial, tabelas e complementos. Em **Configurações gerais → Layout dos PDFs de publicações**, o administrador define papel, orientação, família tipográfica, tamanho do texto e margens. Fontes e elementos com comportamento de navegador seguem as possibilidades do renderizador de PDF.

Veja também [fluxo editorial](features-editorial-flow.md), [mídia](features-media-quarantine.md) e [site público](features-public-site.md).
