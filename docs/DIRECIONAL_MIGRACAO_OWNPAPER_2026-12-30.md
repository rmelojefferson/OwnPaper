# OwnPaper • Guia de continuidade e migração

30 de dezembro de 2026 · Para quem assume a aplicação

A tarefa é recuperar a edição Django em ambiente privado e validar as áreas abaixo antes de abrir o site. A publicação do código e a ativação de uma instalação são operações separadas. Use o identificador do commit registrado no manifesto do seu pacote. Trabalhe em uma cópia e mantenha a origem intacta até a validação do destino.

## Qual edição recuperar

A `main` entrega o CMS nativo, com aplicação `editorial`, Django 5.2, Python 3.12, PostgreSQL 16, Gunicorn, WhiteNoise, templates e JavaScript. A migração desta revisão termina em `editorial/0050_aceite_de_coautoria`. O painel e o site público compartilham o mesmo projeto. Cada instalação usa banco, cadastro, segredos, cookies, domínio e volumes próprios.

A linha `legacy/wagtail` documenta a arquitetura anterior. Há exportadores na árvore de código para migração. Não execute a composição Wagtail sobre o banco Django. Para trazer uma instalação antiga, siga a [ordem de exportação e importação](reconstrucao.md) em bases separadas. Um banco nativo já restaurado dispensa essa importação.

## O que existe e onde trabalhar

| Área | O que conservar e conferir | Entrada no código |
| --- | --- | --- |
| Site e identidade | Home, destaques, carrossel, páginas institucionais, menus e rodapé, paleta, ícones, temas e zoom. Busca, autores, categorias, tags, RSS, sitemap e redirecionamentos. | `config/urls_native.py`, `editorial/urls.py`, `home.py`, `configuracao.py`, `siteconfig.py`, `busca.py`, `templates/` e `static/` dentro de `editorial/` |
| Painel | `/account/login/`, `/admin/` e `/admin/saude/`. Primeiro acesso, termos, TOTP, recuperação, usuários e busca do painel. Administrador, autor, revisor, editor de propostas e comunicação têm permissões próprias. | `contas.py`, `usuarios.py`, `permissoes.py`, `recuperacao.py`, `busca_painel.py` e [papéis](features-roles-permissions.md) |
| Publicação | Rascunho, revisão, comentários internos, decisão, agendamento e versão pública independente. Assinaturas, coautoria, traduções, seções, referências, notas, imagens, vídeo, tabelas e PDF. | `models.py`, `publicacao.py`, `autoria.py`, `complementos.py`, `pdfs.py` e [fluxo editorial](features-editorial-flow.md) |
| Leitores | Identidade única, código por e-mail, Google e ORCID opcionais, perfil, assinatura de autoria, confirmação de coautores, comentários, avaliações e histórico do quiz. | `identidade_conta.py`, `leitores.py`, `oauth_leitor.py`, `orcid.py`, `perfis_autoria.py`, `interacoes.py` e `quiz.py` |
| Propostas | `/submissoes/` é opcional. Modelos DOCX e ODT, conversão, validação de imagens, versões, revisão cega, atribuição manual ou sorteio de dois revisores, pareceres, devoluções e rascunho após aceite. As mídias têm aprovação própria. | `submissoes.py`, `documentos_editaveis.py`, `revisao_submissoes.py`, `manuscritos/` e [guia da submissão](features-indexer-submissions.md) |
| Acervo | Arquivos privados, sanitização por formato, verificação antivírus e entrega autorizada. Indexador bibliográfico genérico, registros, autores, citações, busca e CSV. | `arquivos.py`, `antivirus.py`, `midias.py`, `indexador.py` e `indexador_views.py` |
| Relacionamento | Contato, atribuição, resposta, inscrições, campanhas e descadastro. Fila de e-mail com validade. Página de apoio com meios configuráveis. | `contato.py`, `newsletter.py`, `envios.py`, `apoio.py` e [comunicação](features-communication.md) |
| Operação | Consentimento, métricas, retenção, exportação e pedidos de privacidade. Trilha de auditoria, saúde, cópias, restauração e WebDAV opcional. | `privacidade.py`, `dados_pessoais.py`, `auditoria.py`, `backups.py` e `management/commands/` |

As referências curtas na tabela são relativas a `editorial/`. Para alterações de esquema, consulte `models.py` e `migrations/`. A suíte está em `tests.py` e `test_migracao.py`.

## Processos e dependências

- Use `compose.native.yaml`, `Dockerfile.native` e `requirements.native.txt`. A etapa Node compila Tiptap com o lockfile de `editorial/frontend/`. O resultado entra em `static/native-bundle/` antes de `collectstatic`. A imagem também instala FFmpeg, librsvg e Pandoc.
- O serviço `db` mantém PostgreSQL. `migrations` usa o proprietário do banco para aplicar o esquema e `configurar_papel_banco`. `web` e `tarefas` usam `ownpaper_app` com privilégios limitados. Confira os papéis depois de qualquer restauração.
- `tarefas` executa publicação agendada, privacidade, e-mails, backups e limpeza de métricas em sequência. O intervalo de 60 segundos começa ao final do ciclo. Antes de ligar, revise a fila e os prazos vencidos. Ao alterar o trabalhador preserve a precedência da privacidade sobre a cópia do mesmo ciclo, teste recuperação após erro e evite repetição acelerada.
- O perfil `antivirus` fornece ClamAV. Habilitar o contêiner e configurar o cliente do aplicativo são duas etapas. Valide um arquivo limpo, uma recusa de teste e a indisponibilidade do serviço antes de abrir uploads.
- O perfil `seo` inclui Ollama e `sugestoes_seo`. A inferência é opcional. Confira o modelo, a memória e a fila antes de habilitar. O CMS também precisa funcionar sem esse perfil.

## Retomada em outra máquina

1. Confira a integridade e a procedência da cópia. Recupere o commit em pasta nova. Obtenha banco e mídias da mesma data por canal privado. Nunca publique esses arquivos, as chaves ou os dados de usuários.
2. Crie os ambientes a partir de `.env.native.example` e `.env.native.db.example`. Use senhas distintas para o proprietário e a aplicação. Configure chave Django, hosts, URL, cookies, CSRF, fuso e proxy. Consulte [configuração](deployment/configuration.md) e [HTTPS](deployment/https-reverse-proxy.md). Preserve o material anterior que for necessário para recuperar dados protegidos até concluir os testes.
3. Mantenha a aplicação inacessível ao público, sem SMTP de saída, WebDAV, integrações de terceiros ou trabalhadores. Para dump SQL de cluster, siga o guia privado do pacote em um PostgreSQL vazio e exclusivo. Para exportação JSON do painel, use [o procedimento do formato nativo](deployment/backup-and-restore.md). Preserve o vínculo entre contas das versões anteriores a `0049`.
4. Reponha a mídia privada em `/app/private_media/native` com permissões do processo. Recrie estáticos pela compilação. Compare tabelas e arquivos com o manifesto. Confira o plano de migrações antes de aplicar qualquer mudança. Não crie um novo administrador por padrão sobre um banco restaurado.
5. Execute as verificações abaixo com as configurações dessa cópia. Para a suíte use bancos descartáveis, com dados sintéticos e sem envio. Consulte [testes rápidos](smoke-tests.md).

~~~bash
export DJANGO_SETTINGS_MODULE=config.settings.native
python manage.py check
python manage.py showmigrations editorial --plan
python manage.py migrate --check
python manage.py verificar_auditoria
~~~

6. Teste anônimo e autenticado em desktop e celular. Valide login e segundo fator já existentes, permissões, edição sem vazamento de rascunhos, busca e PDF públicos, aceites de coautoria, anonimato da revisão, privacidade das mídias, consulta ao indexador e quiz. Use exemplos sintéticos para os fluxos que gravam dados.
7. Reconfigure apenas as integrações escolhidas pelo responsável. Revise retornos OAuth, Turnstile, SMTP, consentimentos, domínios de links, dados de apoio, backups e tarefas. Confira filas e destinatários antes de qualquer envio. Faça uma segunda restauração da cópia produzida no destino.
8. Registre a decisão de abertura e um caminho de retorno. Conserve a origem desligada durante o ensaio. Evite duas instâncias processando a mesma fila. Consulte também a [lista de homologação](deployment/homologacao-checklist.md).

## Resultado esperado do próximo agente

Entregue ao titular um relatório privado datado, com a revisão e a versão do PostgreSQL, tabelas e mídias conferidas, migrações, testes, falhas, integrações que continuam inativas e a decisão sobre a abertura. Informe o local de recuperação e quem controla o acesso por canal reservado. Exclua dados pessoais, senhas, tokens, registros de leitores e documentos editoriais do retorno público. Qualquer correção de código deve passar novamente pelos testes e revisão de arquivos antes do envio ao Git.
