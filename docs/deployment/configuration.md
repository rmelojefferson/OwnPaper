# Configuração por ambiente

A edição Django lê as variáveis em `config/settings/native.py`. O Compose usa `.env.native` por padrão. Os valores abaixo são nomes de variáveis e exemplos de configuração. Mantenha o arquivo real fora do Git.

| Grupo | Variáveis |
| --- | --- |
| Identidade | `OWNPAPER_SITE_NAME`, `DJANGO_TIME_ZONE` |
| Origem, hosts e porta | `OWNPAPER_NATIVE_PUBLIC_BASE_URL`, `OWNPAPER_NATIVE_ALLOWED_HOSTS`, `OWNPAPER_NATIVE_HTTP_PORT` |
| Sessão e proxy | `OWNPAPER_NATIVE_SECRET_KEY`, `OWNPAPER_NATIVE_CSRF_TRUSTED_ORIGINS`, `OWNPAPER_NATIVE_SSL_REDIRECT`, `OWNPAPER_NATIVE_HSTS_SECONDS`, `OWNPAPER_NATIVE_COOKIE_SECURE`, `OWNPAPER_NATIVE_TRUST_HTTPS_PROXY`, `OWNPAPER_NATIVE_PROXIES` |
| Banco | `OWNPAPER_NATIVE_DB_NAME`, `OWNPAPER_NATIVE_DB_HOST`, `OWNPAPER_NATIVE_DB_USER`, `OWNPAPER_NATIVE_DB_PASSWORD` |
| Desenvolvimento | `OWNPAPER_NATIVE_DEBUG`, `OWNPAPER_NATIVE_SQLITE` |
| SMTP | `DJANGO_EMAIL_BACKEND`, `DJANGO_EMAIL_HOST`, `DJANGO_EMAIL_PORT`, `DJANGO_EMAIL_HOST_USER`, `DJANGO_EMAIL_HOST_PASSWORD`, `DJANGO_EMAIL_USE_TLS`, `DJANGO_EMAIL_USE_SSL`, `DJANGO_DEFAULT_FROM_EMAIL`, `DJANGO_EMAIL_TIMEOUT` |
| Upload | `OWNPAPER_NATIVE_MEDIA_ROOT`, `OWNPAPER_VIDEO_MAX_MB`, `OWNPAPER_CLAMAV_ENABLED`, `OWNPAPER_CLAMAV_HOST`, `OWNPAPER_CLAMAV_PORT`, `OWNPAPER_CLAMAV_TIMEOUT` |
| Formulários | `OWNPAPER_TURNSTILE_SITE_KEY`, `OWNPAPER_TURNSTILE_SECRET_KEY` |
| Leitores | `OWNPAPER_OAUTH_GOOGLE_CLIENT_ID`, `OWNPAPER_OAUTH_GOOGLE_CLIENT_SECRET`, `OWNPAPER_OAUTH_ORCID_CLIENT_ID`, `OWNPAPER_OAUTH_ORCID_CLIENT_SECRET` |
| Recursos públicos | `OWNPAPER_CONTATO_ATIVO`, `OWNPAPER_NEWSLETTER_ATIVA`, `OWNPAPER_COMENTARIOS_ATIVOS`, `OWNPAPER_SUBMISSOES_ATIVAS`, `OWNPAPER_SUBMISSOES_ORCID_OBRIGATORIO` (regra inicial, ajustável no painel de Submissões), `OWNPAPER_QUIZ_ATIVO`, `OWNPAPER_QUIZ_REQUER_LOGIN`, `OWNPAPER_INDEXADOR_SLUG` |
| Rotinas | `OWNPAPER_NATIVE_BACKUP_ROOT`, `OWNPAPER_BACKUP_AGENDADO`, `OWNPAPER_BACKUP_RETENCAO_DIAS`, `OWNPAPER_BACKUP_WEBDAV_URL`, `OWNPAPER_BACKUP_WEBDAV_USER`, `OWNPAPER_BACKUP_WEBDAV_PASSWORD` |
| Privacidade | `OWNPAPER_ANALYTICS_ATIVO`, `OWNPAPER_ANALYTICS_RETENCAO_DIAS`, `OWNPAPER_PRIVACIDADE_PRAZO_DIAS`, `OWNPAPER_PRIVACIDADE_CONTROLADOR`, `OWNPAPER_PRIVACIDADE_CONTATO`, `OWNPAPER_PANEL_TERMS_VERSION`, `OWNPAPER_PANEL_TERMS_REQUIRED` |

## Produção e ambiente local

- Use a origem pública completa, como `https://revista.example.org`, e informe os hosts separadamente. Valores em lista usam vírgulas. As origens CSRF incluem o esquema. Os proxies confiáveis aceitam IPs ou redes CIDR.
- Use `OWNPAPER_NATIVE_SSL_REDIRECT=1` e `OWNPAPER_NATIVE_COOKIE_SECURE=1` com HTTPS. Para desenvolvimento local em HTTP, o arquivo de exemplo define ambos como zero.
- O PostgreSQL é o banco do Compose. SQLite é uma alternativa para desenvolvimento e testes isolados. O Compose usa `ownpaper_app` no site e nas tarefas e `ownpaper_native` nas migrações. A senha do proprietário fica em `.env.native.db`.
- O HSTS vale por um dia por padrão para a origem pública HTTPS.
- O nome de ambiente define o painel e o autenticador. O nome público pode ser editado no painel.
- A entrada pública de propostas fica desligada por padrão. O quiz público aceita visitantes por padrão.

O [painel](../features-settings-operations.md) salva decisões de conteúdo e aparência. Credenciais, integrações e conectividade ficam no ambiente. Consulte também [SMTP e formulários](email-and-forms-hardening.md).

## Identificação no aviso de privacidade

A página pública em `/privacidade/` traz o aviso de privacidade, os termos e a política de cookies. Configure `OWNPAPER_PRIVACIDADE_CONTROLADOR` com o nome da pessoa ou organização responsável por aquela instalação e `OWNPAPER_PRIVACIDADE_CONTATO` com o endereço que atende os titulares. A equipe pode publicar uma página institucional com o caminho `privacidade` para acrescentar a identificação do encarregado, as finalidades específicas, os prestadores e os prazos da instalação. O conteúdo dos termos publicados em `termos-de-uso` ou `termos` aparece na seção de termos da página unificada.
