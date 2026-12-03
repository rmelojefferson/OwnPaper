# Reconstrução do OwnPaper em Django

A implementação nativa está em desenvolvimento. Use um banco separado para executá-la e mantenha a instalação atual em seu fluxo de atualização normal até verificar a paridade.

## Ambiente de desenvolvimento

O código nativo usa Python 3.12, Django 5.2, Django OTP e templates Django com JavaScript e CSS locais. PostgreSQL 16 é o banco da reconstrução. SQLite permite desenvolvimento e testes rápidos.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.native.txt
npm --prefix editorial/frontend ci
npm --prefix editorial/frontend run build

export DJANGO_SETTINGS_MODULE=config.settings.native
export OWNPAPER_NATIVE_DEBUG=1
export OWNPAPER_NATIVE_SQLITE=1

python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

O editor usa Tiptap com compilação local e modo HTML para conteúdo que o editor visual ainda não representa. A imagem de teste pode ser montada com `docker build -f Dockerfile.native .`.

O painel usa `/admin/` e o login usa `/account/login/`. No primeiro acesso, configure o autenticador e aceite os termos. A navegação, o tema e o zoom de leitura de 80% a 200% seguem o padrão funcional do painel de referência. As preferências de leitura são locais ao navegador.

## Compose da reconstrução

Copie `.env.native.example` para `.env.native` e defina uma chave e uma senha exclusivas. O Compose nativo usa volumes próprios e abre a porta configurada somente no loopback.

```bash
docker compose --env-file .env.native -f compose.native.yaml up --build -d
docker compose --env-file .env.native -f compose.native.yaml exec web python manage.py createsuperuser
```

O serviço `tarefas` processa publicações agendadas, a fila de e-mail, backups, retenção de métricas e pedidos de exclusão já confirmados. O exemplo local envia e-mails para o console. Para usar SMTP ou conectar cópias externas, preencha a configuração da instalação e valide os serviços em ambiente separado.

## Configuração por instalação

| Variável | Uso |
| --- | --- |
| `OWNPAPER_SITE_NAME` | Nome do painel e do autenticador. Também define a identidade pública inicial |
| `OWNPAPER_NATIVE_PUBLIC_BASE_URL` | Origem HTTP ou HTTPS para links emitidos pela aplicação |
| `OWNPAPER_NATIVE_ALLOWED_HOSTS` | Lista de hosts separados por vírgulas |
| `OWNPAPER_NATIVE_CSRF_TRUSTED_ORIGINS` | Origens confiáveis separadas por vírgulas |
| `OWNPAPER_NATIVE_SECRET_KEY` | Chave exclusiva da instalação |
| `OWNPAPER_NATIVE_DB_NAME`, `OWNPAPER_NATIVE_DB_HOST`, `OWNPAPER_NATIVE_DB_USER`, `OWNPAPER_NATIVE_DB_PASSWORD` | Banco PostgreSQL separado |
| `OWNPAPER_INDEXADOR_SLUG` | Segmento dos endereços de detalhe e exportação do indexador |
| `OWNPAPER_NATIVE_MEDIA_ROOT` | Diretório privado para arquivos sanitizados e avaliação |
| `OWNPAPER_SUBMISSOES_ATIVAS` | Permite a entrada pública de propostas. Desligado por padrão |
| `OWNPAPER_SUBMISSOES_ORCID_OBRIGATORIO` | Exige ORCID quando o envio público está habilitado |
| `OWNPAPER_NATIVE_PROXIES` | IPs ou redes dos proxies autorizados a informar o endereço do visitante |
| `OWNPAPER_NATIVE_BACKUP_ROOT` | Volume privado para backups |
| `OWNPAPER_BACKUP_AGENDADO`, `OWNPAPER_BACKUP_RETENCAO_DIAS` | Agenda diária e retenção da cópia local |
| `OWNPAPER_BACKUP_WEBDAV_URL`, `OWNPAPER_BACKUP_WEBDAV_USER`, `OWNPAPER_BACKUP_WEBDAV_PASSWORD` | Cópia externa HTTPS opcional |
| `OWNPAPER_VIDEO_MAX_MB` | Limite de upload de vídeo. Padrão de 500 MB |
| `OWNPAPER_CLAMAV_ENABLED`, `OWNPAPER_CLAMAV_HOST`, `OWNPAPER_CLAMAV_PORT` | Varredura do CSV quando configurada |

O nome padrão é OwnPaper. Cada instalação fornece seu domínio, banco e chaves por ambiente. O nome configurado em Configurações do site tem prioridade na identidade pública. A base usa as variáveis `DJANGO_EMAIL_*` para o SMTP. Em desenvolvimento local, a saída do e-mail usa o console por padrão.

## Ensaio de migração de contas

Execute `exportar_contas_nativas /caminho/privado/contas.json` com as configurações legadas. O comando lê uma visão consistente do banco e cria um arquivo privado com permissão `0600`. Mantenha o arquivo fora de caminhos públicos, diretórios versionados e logs. Ele contém hashes de senha, sementes TOTP e códigos de recuperação.

No banco novo, execute as migrações nativas e então `importar_contas_nativas /caminho/privado/contas.json` com `config.settings.native`. O destino deve estar vazio de contas e perfis. A importação preserva identificadores, hashes, estado ativo ou inativo, papéis por grupo, termos, identificadores públicos e dados de autenticação. Links legados ficam invalidados e o primeiro acesso exige emissão explícita na nova base. Sessões são renovadas no novo login. Permissões específicas do Wagtail exigem revisão no corte.

Para emitir um novo link de 72 horas em uma conta autorizada e pendente, use `emitir_primeiro_acesso NOME_DE_USUARIO`. A reemissão revoga o link anterior.

## Ensaio de migração de registros

Os pares de comandos abaixo transferem dados por arquivos privados. Exporte com as configurações atuais e importe no banco novo com `config.settings.native`. Em cada comando, passe o caminho do arquivo como argumento.

| Ordem | Origem | Destino |
| --- | --- | --- |
| 1 | `exportar_contas_nativas` | `importar_contas_nativas` |
| 2 | `exportar_auditoria_nativa` | `importar_auditoria_nativa` |
| 3 | `exportar_indexador_nativo` | `importar_indexador_nativo` |
| 4 | `exportar_configuracao_nativa` | `importar_configuracao_nativa` |
| 5 | `exportar_midias_nativas` | `importar_midias_nativas` |
| 6 | `exportar_paginas_institucionais` | `importar_paginas_institucionais` |
| 7 | `exportar_publicacoes_nativas` | `importar_publicacoes_nativas` |

O par de comandos de configuração leva identidade, parâmetros compatíveis da home, rodapé, manutenção, opções de apoio compatíveis e redirecionamentos. Também leva títulos, introduções, metadados e opções compatíveis das páginas de publicações, contato, newsletter, indexador e quiz. A instalação de destino carrega credenciais e endereços de serviço pelo seu próprio ambiente.

O importador da auditoria confere a sequência e os hashes originais antes de anexar novos eventos. O do indexador preserva IDs, slugs e a ordem dos autores. O de páginas preserva IDs, endereços e as versões de trabalho e publicada. Publicações compatíveis carregam as versões, a autoria, os complementos, as traduções manuais, as taxonomias e o catálogo de quiz. O histórico inclui leitores, comentários e respostas, pareceres privados e avaliações anônimas no agregado público. Os identificadores de cookies e endereços IP de interações ficam no backup de origem quando houver obrigação de conservá-los.

Os comandos de mídia recebem uma pasta em vez de um arquivo. A exportação cria a pasta com permissão `0700` e grava o manifesto e os arquivos com `0600`. Em um ensaio sobre volumes copiados, aponte `DJANGO_MEDIA_ROOT` e `OWNPAPER_PRIVATE_MEDIA_ROOT` para as cópias da mídia legada. A importação verifica o SHA-256 e reaplica a sanitização nativa para JPEG, PNG, WebP, PDF, MP4 e WebM. Um formato incompatível interrompe o lote. São preservadas as capas de artigos e páginas, as fotos dos autores, as situações da quarentena e os vínculos de imagens e documentos da biblioteca no corpo das matérias. O armazenamento mantém os arquivos privados até existir uma referência pública autorizada. Incorporações externas, blocos com marcadores legados e restrições de acesso exigem tratamento próprio. O exportador de artigos interrompe a operação ao encontrar uma dessas dependências.

Sessões de estudo, respostas e dúvidas antigas são importadas no histórico do quiz com o identificador original, a pessoa leitora, os vínculos editoriais e os dados do registro. A exportação e a exclusão de dados da conta incluem esse histórico. O backup integral do banco de origem e dos volumes conserva as tabelas operacionais do Wagtail e os pacotes antigos de backup para consulta ou reversão.

## Cobertura e critérios de paridade

Compare as duas versões com cópias do mesmo banco e dos volumes. Confira código HTTP, redirecionamento e tipo de resposta das rotas públicas, incluindo o login administrativo, o RSS, o sitemap e `robots.txt`. No painel, teste em um navegador o primeiro acesso com QR Code, o aceite dos termos e o salvamento de um rascunho sem notas nem traduções. Use registros de teste para verificar a versão pública de uma matéria, o acesso aos arquivos aprovados e o bloqueio de rascunhos e da quarentena.

| Área | Implementação nativa atual | Trabalho de paridade |
| --- | --- | --- |
| [Painel](features-admin.md) e [permissões](features-roles-permissions.md) | Navegação responsiva, painel de publicações, zoom, tema, OTP, termos, identificação pública, importação, gestão de contas editoriais, links de primeiro acesso e busca global com escopo de acesso | Mudanças entre administradores com dupla confirmação e convites administrativos por e-mail |
| [Publicações](features-publications.md) e [fluxo editorial](features-editorial-flow.md) | Versões de trabalho e pública, revisão atribuída com múltiplos revisores, taxonomias com aprovação, coautoria confirmável, atribuição aleatória, comentários de revisão, decisões, prévia, publicação direta, agendamento, histórico, editor visual, complementos, âncoras, traduções manuais e PDF com QR | Blocos e controles específicos do editor legado, confirmação excepcional por admin e ordenação manual da autoria, anotações com seleção visual de trechos, referências bibliográficas estruturadas, mídia no corpo e paridade de renderização do PDF |
| [Site público](features-public-site.md) | Home de publicações recentes, listagens, páginas de autor e taxonomias, busca de publicações com termos combinados e filtros, RSS, sitemap, páginas institucionais, menu, rodapé, manutenção, apoio e preferência de cookies | Blocos avançados da home, histórico completo da árvore institucional, tradução e expansão de busca, SEO completo e idioma |
| [Indexador e submissões](features-indexer-submissions.md) | Indexador bibliográfico com CSV, filtros e histórico. Submissões com PDF privado, conta pública, triagem, ORCID opcional e conversão em rascunho | Edição manual de registros, configuração completa da página e migração das submissões legadas |
| [Mídia](features-media-quarantine.md) e [quiz](features-quiz.md) | Quarentena, prévia autorizada, sanitização de imagem/PDF/vídeo, avaliação de capa e anexos, migração de capas, fotos e mídia da biblioteca no corpo das matérias. Catálogo de quiz, estudo e quiz em publicação e importação do histórico | Incorporações externas e marcadores legados de mídia, gestão das dúvidas e filtros completos do catálogo |
| [Comunicação](features-communication.md) | Contato com atribuição e respostas, fila SMTP, newsletter com duplo aceite, CSV e campanhas segmentadas | Modelos reutilizáveis, campanhas consolidadas, notificações de publicações e migração da comunicação legada |
| [Operações](features-settings-operations.md) e [privacidade](features-privacy-analytics.md) | Auditoria, backups, verificação de cópias, saúde operacional, redirecionamentos, conta pública por código, comentários moderados, migração de comentários e avaliações, estatísticas mediante consentimento e solicitações públicas verificadas por e-mail | Configuração completa da instalação de origem, histórico completo de privacidade e estatísticas avançadas, OAuth e validação das integrações externas com credenciais próprias |

No ambiente local, o processamento de vídeo requer ffmpeg e ffprobe. A imagem Docker inclui os dois. Em uma instalação de teste, monte o diretório de mídia como volume privado.

Rode `python manage.py test editorial` com as configurações nativas. Confira os testes também no PostgreSQL antes de marcar um fluxo como concluído. Execute `publicar_agendadas` periodicamente para processar publicações programadas e `verificar_auditoria` para conferir a cadeia de atividade.

Execute `processar_emails` para enviar mensagens da fila. O comando registra as falhas e deixa envios interrompidos para conferência antes de um reenvio. Use `limpar_metricas_nativas` para aplicar a retenção configurada. A agenda e as solicitações de backup são processadas por `processar_backups`. Use `preparar_restauracao_nativa ARQUIVO --sha256 VALOR --destino PASTA_NOVA` para validar e extrair uma cópia. Com `config.settings.native` apontando para um banco novo e com a fila de e-mail desligada, rode `migrate`, carregue `PASTA_NOVA/dados.json` com `loaddata` e coloque os arquivos de `PASTA_NOVA/midia/` no volume configurado em `OWNPAPER_NATIVE_MEDIA_ROOT`. Execute `verificar_auditoria` e valide as rotas e referências de mídia antes de iniciar os serviços.

Antes do corte, faça um ensaio com banco e mídia copiados em ambiente isolado. Compare volumes e identificadores, slugs e URLs, versões públicas e privadas, verificações de acesso e arquivos. Valide a restauração e a reversão em cópias antes de trocar a aplicação. Recursos específicos de instalações derivadas são migrados na implantação delas.
