# Publicação no GitHub

O repositório público é [rmelojefferson/OwnPaper](https://github.com/rmelojefferson/OwnPaper). A branch `main` apresenta a edição Django. A branch `legacy/wagtail` preserva a linha anterior para consulta e migração.

## Publicar código

1. Revise o diff em relação ao GitHub. Inclua os arquivos de código, migrações, documentação e exemplos genéricos.
2. Confira que bancos, mídia de instalações, contas, arquivos `.env` reais, certificados, arquivos de sessão e backups ficam fora do commit.
3. Execute os [testes](../smoke-tests.md), construa a imagem nativa e rode o [checklist de homologação](homologacao-checklist.md).
4. Atualize a branch pública preservando o histórico. Caso a branch tenha avançado, revise a integração antes de enviar.
5. Depois do envio, confira o commit e o README exibidos no GitHub.

## Publicar documentação

O GitHub Pages serve a documentação estática da branch `gh-pages`. Na raiz do repositório:

~~~bash
python -m venv .venv-docs
source .venv-docs/bin/activate
pip install -r docs/requirements.txt
mkdocs build --strict
mkdocs gh-deploy --remote-name origin --remote-branch gh-pages
~~~

Use o nome remoto configurado em seu clone. O diretório gerado `site/` fica fora da branch de código. Após a publicação, confira o [site de documentação](https://rmelojefferson.github.io/OwnPaper/).
