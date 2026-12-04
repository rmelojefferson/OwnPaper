# Testes rápidos

Com o [ambiente nativo](deployment/installation.md) ativo:

~~~bash
docker compose -f compose.native.yaml --env-file .env.native exec web python manage.py check
docker compose -f compose.native.yaml --env-file .env.native exec web python manage.py makemigrations --check --dry-run
docker compose -f compose.native.yaml --env-file .env.native exec web python manage.py migrate --check
~~~

Rode os testes com um banco descartável. Para SQLite em uma imagem de teste:

~~~bash
docker build -f Dockerfile.native -t ownpaper:test .
docker run --rm --network none \
  -e OWNPAPER_NATIVE_DEBUG=1 \
  -e OWNPAPER_NATIVE_SQLITE=1 \
  -e OWNPAPER_NATIVE_DB_NAME=/tmp/ownpaper.db \
  ownpaper:test python manage.py test editorial --noinput
~~~

Rode a mesma suíte com PostgreSQL em um banco de teste separado, omitindo o modo SQLite e informando as credenciais do ambiente de teste.

## Rotas e comportamento

- Abra `/`, `/busca/`, `/publicacoes/`, `/apoio/`, `/quiz/`, `/rss.xml` e `/sitemap.xml`.
- Confira o redirecionamento do painel sem sessão e a navegação após login com TOTP.
- No quiz, confirme seletores únicos e caixas de seleção em questões distintas, inclusive dentro de uma matéria.
- Confira o formulário de apoio, a visibilidade de cada meio e uploads autorizados.
- Valide com o [checklist de homologação](deployment/homologacao-checklist.md) antes de publicar.
