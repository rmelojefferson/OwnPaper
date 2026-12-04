# Política de segurança

Reporte uma vulnerabilidade pelo [canal privado de segurança do GitHub](https://github.com/rmelojefferson/OwnPaper/security/advisories/new), se habilitado. Se o canal estiver indisponível, peça um meio privado de contato em uma issue, sem incluir dados pessoais, segredos ou instruções de exploração.

## Operação

- Use HTTPS, origem CSRF e hosts restritos. Configure o proxy de confiança e os cookies seguros de acordo com o domínio.
- Guarde a chave do Django, credenciais PostgreSQL, SMTP, Turnstile e OAuth em ambiente privado.
- Use contas individuais com TOTP no painel e revise os papéis.
- Configure o ClamAV quando precisar da varredura adicional de uploads. O backend também aplica validação, sanitização e controle de acesso à mídia.
- Valide o backup, a restauração e a atualização das dependências em uma instalação isolada.
- A cadeia de auditoria fornece evidência de alteração na aplicação. Infraestrutura e retenção são responsabilidades do operador.

Consulte [HTTPS](docs/deployment/https-reverse-proxy.md), [configuração](docs/deployment/configuration.md) e [validação](docs/deployment/homologacao-checklist.md). A manutenção acompanha as instalações do mantenedor. Forks definem suas próprias versões suportadas.
