# Comunicação e e-mails

## Contato

O formulário público em `/contato/` envia o registro à caixa de entrada da instalação. A equipe pode atribuir atendimento, registrar estado, responder, encaminhar e conferir o histórico conforme seu papel. A tela usa os registros que o operador tem permissão de consultar.

## Newsletter

O formulário público ativa a inscrição assim que o leitor envia o e-mail e marca a opção específica de receber a newsletter. O evento `inscricao_consentimento_v1` guarda a data e a versão do consentimento mostrado no formulário. O fluxo permite cancelar pelo link de cada campanha ou solicitar esse link na página da newsletter. Inscrições antigas que ficaram pendentes podem ser feitas novamente no próprio formulário.

No painel, o administrador revisa a mensagem e o público antes de confirmar o envio. A fila verifica novamente se cada inscrição está ativa e com consentimento. O importador CSV oferece um modelo para contatos já autorizados pela instalação.

O serviço `tarefas` executa `processar_emails` periodicamente. Ele registra falhas. Confira o estado da fila antes de reenviar. [SMTP e formulários](deployment/email-and-forms-hardening.md)
