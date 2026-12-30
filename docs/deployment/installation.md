# Instalação com Docker

O OwnPaper usa Docker Compose para iniciar PostgreSQL, migrar o banco, servir o Django e processar tarefas periódicas. A imagem inclui o editor compilado, os estáticos, FFmpeg e o conversor de SVG.

## Instalação local

~~~bash
git clone https://github.com/rmelojefferson/OwnPaper.git
cd OwnPaper
cp .env.native.example .env.native
cp .env.native.db.example .env.native.db
chmod 600 .env.native .env.native.db
~~~

Preencha `OWNPAPER_NATIVE_SECRET_KEY` e `OWNPAPER_NATIVE_DB_PASSWORD` em `.env.native` e use uma senha distinta em `POSTGRES_PASSWORD` em `.env.native.db`. O exemplo permite acesso local por HTTP e envia e-mails ao console. Depois rode:

~~~bash
docker compose -f compose.native.yaml --env-file .env.native up -d --build
docker compose -f compose.native.yaml --env-file .env.native exec web python manage.py createsuperuser
docker compose -f compose.native.yaml --env-file .env.native ps
~~~

O site atende em `http://localhost:8000/` por padrão. O painel fica em `/admin/`. Entre com a conta criada, confirme o segundo fator TOTP e aceite os termos. As migrações preenchem a configuração inicial da marca, das redes e da página de apoio.

## Produção

O Compose publica o aplicativo no endereço de loopback. Configure um [proxy HTTPS](https-reverse-proxy.md) e [ajuste o ambiente](configuration.md) para o domínio, cookies, origem CSRF e SMTP reais. Os volumes `database`, `media` e `backups` pertencem a esta instalação. Guarde cópias verificadas fora deles.

| Serviço | Função |
| --- | --- |
| `db` | PostgreSQL |
| `migrations` | Aplica migrações e provisiona o papel restrito `ownpaper_app` |
| `web` | Gunicorn e Django |
| `tarefas` | Publicações agendadas, e-mails, backups, retenção e privacidade |

## Atualizar ou migrar

Crie um backup e teste a nova imagem com os dados de uma instalação isolada. Em seguida, reconstrua os serviços e confirme a execução das migrações e a resposta das rotas [de homologação](homologacao-checklist.md). Quem mantém uma instalação Wagtail pode usar os exportadores e importadores do [guia de migração](../reconstrucao.md).

Em instalações existentes com uma única senha PostgreSQL, preserve a senha atual em `POSTGRES_PASSWORD` no novo arquivo privado `.env.native.db`. Defina uma senha nova para `OWNPAPER_NATIVE_DB_PASSWORD` em `.env.native`. Para usar outro caminho, defina `OWNPAPER_NATIVE_DB_OWNER_ENV_FILE`.
