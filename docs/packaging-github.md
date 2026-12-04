# Empacotamento

O repositório entrega o código Django, os exportadores Wagtail, os exemplos de ambiente e a documentação. O build usa o `Dockerfile.native` e o `compose.native.yaml`. O editor é compilado na imagem a partir do lockfile. A instalação cria sua própria configuração e seus usuários.

Antes de empacotar, compare o conteúdo do Git com a lista de arquivos esperada. Arquivos reais de ambiente, mídia, contas, backups, bancos, logs e certificados pertencem à instalação. Código, assets versionados, condições de licença e documentação pertencem ao pacote.

- [Licenças e terceiros](licensing-third-party.md)
- [Testes rápidos](smoke-tests.md)
- [Publicação no GitHub](deployment/github-publication.md)
