# OwnPaper

<p align="center">
  <img src="docs/assets/brand/ownpaper-logo-wordmark.svg" alt="OwnPaper" width="600">
</p>

OwnPaper é um CMS editorial de código aberto e auto-hospedado. A edição principal usa Django 5.2 LTS, templates e JavaScript próprios, PostgreSQL e Docker Compose. O painel de gestão e o site público compartilham a aplicação `editorial`.

- **Gestão editorial** com autores e coautores, versões, revisão, agendamento, publicação e auditoria.
- **Site público** com home configurável, busca, páginas institucionais, autores, categorias, tags, RSS e sitemap. As matérias podem ter tabelas, notas, referências, mídia e PDF.
- **Participação de leitores** com comentários moderados, avaliações, quiz de estudo e quiz nas matérias. O acesso por e-mail pode ser complementado com Google e ORCID.
- **Comunicação e operação** com contato, newsletter, biblioteca de mídia, indexador bibliográfico de uso geral, backups e solicitações de privacidade.
- **Identidade e apoio** configuráveis no painel, incluindo temas, logos, links sociais, Pix e serviços externos de doação.

Quem assume uma instalação existente deve começar pelo [guia de continuidade e migração](docs/DIRECIONAL_MIGRACAO_OWNPAPER_2026-12-30.md).

## Começar com Docker

Requisitos locais: Docker com o plugin Compose. No repositório, crie os arquivos privados de configuração.

~~~bash
cp .env.native.example .env.native
cp .env.native.db.example .env.native.db
chmod 600 .env.native .env.native.db
~~~

Defina valores distintos para `OWNPAPER_NATIVE_SECRET_KEY` e `OWNPAPER_NATIVE_DB_PASSWORD` em `.env.native` e para `POSTGRES_PASSWORD` em `.env.native.db`. Em seguida, construa a imagem, rode as migrações e crie o administrador.

~~~bash
docker compose -f compose.native.yaml --env-file .env.native up -d --build
docker compose -f compose.native.yaml --env-file .env.native exec web python manage.py createsuperuser
~~~

Abra o [site público](http://localhost:8000/) ou o [painel de gestão](http://localhost:8000/admin/). O primeiro acesso ao painel passa pelo cadastro do autenticador e pelo aceite dos termos. A instalação é inicializada com a marca OwnPaper, campos editáveis e sem contas ou conteúdo de demonstração.

Para publicar em HTTPS, siga os guias de [instalação](docs/deployment/installation.md) e [configuração](docs/deployment/configuration.md).

## Desenvolvimento e migração

- [Arquitetura, ambiente local e migração da linha Wagtail](docs/reconstrucao.md)
- [Guias de uso e operação](https://rmelojefferson.github.io/OwnPaper/)
- [Testes e homologação](docs/smoke-tests.md)
- [Como contribuir](CONTRIBUTING.md) e [política de segurança](SECURITY.md)

O código legado e os exportadores estão em `conteudo/`, `home/` e nas configurações Wagtail. Eles permitem extrair dados de instalações anteriores para a edição Django. A linha Wagtail pode ser consultada na [branch legacy/wagtail](https://github.com/rmelojefferson/OwnPaper/tree/legacy/wagtail).

## Licença e manutenção

O código do OwnPaper é distribuído sob licença [MIT](LICENSE). As dependências mantêm suas licenças individuais. [Avisos de terceiros](THIRD_PARTY_NOTICES.md)

Projeto desenvolvido em conjunto com OpenAI Codex. O mantenedor prioriza as necessidades das próprias instalações. Forks podem evoluir de forma independente.
