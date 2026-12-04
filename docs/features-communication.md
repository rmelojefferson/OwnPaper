# Comunicação e e-mails

## Contato

O formulário público em `/contato/` envia o registro à caixa de entrada da instalação. A equipe pode atribuir atendimento, registrar estado, responder, encaminhar e conferir o histórico conforme seu papel. A tela usa os registros que o operador tem permissão de consultar.

## Newsletter

O leitor solicita inscrição ou cancelamento e confirma pelo link enviado por e-mail. No painel, o administrador acompanha inscritos, campanhas e entregas enfileiradas. O importador CSV oferece um arquivo de modelo. As campanhas devem usar contatos autorizados conforme as regras da instalação.

O serviço `tarefas` executa `processar_emails` periodicamente. Ele registra falhas. Confira o estado da fila antes de reenviar. [SMTP e formulários](deployment/email-and-forms-hardening.md)
