# SMTP, autenticação pública e formulários

## E-mail

Configure `DJANGO_EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend`, o servidor, a porta, as credenciais e `DJANGO_DEFAULT_FROM_EMAIL`. Use TLS ou SSL de acordo com o provedor. O serviço `tarefas` consome a fila. Antes do corte, valide entrega, confirmação, retorno, recuperação de conta e envio de newsletter com destinatários autorizados.

## Turnstile

Configure `OWNPAPER_TURNSTILE_SITE_KEY` e `OWNPAPER_TURNSTILE_SECRET_KEY` juntas. O backend verifica o token, a ação e o domínio da origem pública nos formulários que integram o serviço. Aplique os testes com as chaves e o domínio da instalação.

## Google e ORCID

O login de leitor por e-mail usa código. Para habilitar provedores externos, cadastre as credenciais correspondentes e use o retorno HTTPS do próprio site.

| Provedor | Caminho de retorno |
| --- | --- |
| Google | `/leitor/retorno/google/` |
| ORCID | `/leitor/retorno/orcid/` |

No provedor, registre a URL exata que resulta da origem pública mais o caminho. O painel da equipe usa credenciais próprias e TOTP. [Variáveis de ambiente](configuration.md)

## Revisão operacional

Teste permissões, mensagens de erro, moderação, limites de formulário e sanitização nos fluxos habilitados. Para uploads, confira a aprovação e a entrega restrita pelo backend. O [checklist de homologação](homologacao-checklist.md) organiza os pontos para o corte.
