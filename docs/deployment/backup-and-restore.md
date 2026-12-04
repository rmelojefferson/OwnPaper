# Backup e restauração

O painel **Operação → Backups** permite solicitar um pacote com ou sem mídia. O serviço `tarefas` chama `processar_backups` e registra o estado. As variáveis de ambiente definem armazenamento, agendamento, retenção e cópia opcional via WebDAV HTTPS. Guarde os arquivos e as credenciais operacionais fora do repositório.

## Ensaio de restauração

1. Valide o pacote e extraia em uma pasta nova com `python manage.py preparar_restauracao_nativa PACOTE --sha256 SHA256 --destino PASTA_NOVA`.
2. Configure uma instância separada, mantenha a fila de e-mail desligada e rode `python manage.py migrate`.
3. Carregue `PASTA_NOVA/dados.json` com `python manage.py loaddata`. Se o pacote inclui mídia, restaure `PASTA_NOVA/midia/` no volume privado.
4. Rode `python manage.py verificar_auditoria` e confira arquivos, login, publicações, referências e URLs.
5. Teste a passagem do tráfego e mantenha um caminho de volta para o ambiente anterior.

Guarde separadamente os segredos externos necessários à operação. Consulte [configuração do ambiente](configuration.md) e [testes](../smoke-tests.md).
