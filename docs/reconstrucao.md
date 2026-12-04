# Arquitetura e migração para Django

A edição principal executa Django com o painel e o site público na aplicação `editorial`. PostgreSQL é o banco de implantação. SQLite permite desenvolvimento e testes isolados. O código Wagtail preservado no repositório serve às instalações legadas e aos comandos de exportação.

## Onde está o código

| Caminho | Responsabilidade |
| --- | --- |
| `config/settings/native.py`, `config/urls_native.py` | Ambiente, integrações, middleware e ponto de entrada nativo |
| `editorial/urls.py` | Rotas públicas, do painel e da conta de leitor |
| `editorial/models.py`, `editorial/migrations/` | Dados editoriais, operação do site e evolução do esquema |
| `editorial/views.py`, `editorial/publicacao.py`, `editorial/forms.py` | Publicações, versionamento, visões e formulários editoriais |
| `editorial/quiz.py`, `editorial/interacoes.py`, `editorial/leitores.py`, `editorial/oauth_leitor.py` | Participação, quiz, histórico e autenticação pública |
| `editorial/configuracao.py`, `editorial/home.py`, `editorial/siteconfig.py` | Configuração persistida do site, identidade e página inicial |
| `editorial/arquivos.py`, `editorial/midias.py`, `editorial/pdfs.py` | Sanitização, biblioteca, entrega autorizada e renderização de PDF |
| `editorial/contato.py`, `editorial/newsletter.py`, `editorial/indexador_views.py` | Comunicação e catálogo bibliográfico |
| `editorial/privacidade.py`, `editorial/dados_pessoais.py`, `editorial/auditoria.py`, `editorial/backups.py` | Privacidade, métricas, auditoria e cópias |
| `editorial/templates/`, `editorial/static/`, `editorial/frontend/` | Templates, assets locais e código fonte do editor Tiptap |
| `editorial/management/commands/`, `editorial/tests.py`, `editorial/test_migracao.py` | Operação, migração e testes |
| `conteudo/management/commands/` | Exportadores executados com a configuração Wagtail |

A versão de trabalho da publicação e a versão pública são guardadas separadamente. A busca, o site público e o PDF consultam a versão pública. A aplicação de mídias controla o acesso aos arquivos no volume privado. O quiz guarda na sessão um instantâneo das perguntas, o que permite reaplicar a regra de seleção e apresentar o histórico com os dados daquela rodada.

## Desenvolvimento local sem Docker

Com Python 3.12, Node e npm disponíveis, instale as dependências nativas e compile o editor. Para testar vídeo e SVG, instale FFmpeg e librsvg no sistema.

~~~bash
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
~~~

O [Compose](deployment/installation.md) inclui banco PostgreSQL, serviços periódicos e ferramentas do sistema. Para validar mudanças nos dois bancos, consulte [Testes rápidos](smoke-tests.md).

## Migrar uma instalação Wagtail

Trabalhe com uma cópia, um banco nativo novo e volumes separados. Rode as exportações na origem com a configuração Wagtail e as importações no destino com `DJANGO_SETTINGS_MODULE=config.settings.native` após `migrate`. Cada comando usa um caminho privado para o arquivo ou pasta do artefato. Consulte `--help` para as opções de cada um.

| Ordem | Exportar na origem | Importar no destino |
| --- | --- | --- |
| 1 | `exportar_contas_nativas` | `importar_contas_nativas` |
| 2 | `exportar_auditoria_nativa` | `importar_auditoria_nativa` |
| 3 | `exportar_midias_nativas` | `importar_midias_nativas` |
| 4 | `exportar_configuracao_nativa` | `importar_configuracao_nativa` |
| 5 | `exportar_paginas_institucionais` | `importar_paginas_institucionais` |
| 6 | `exportar_publicacoes_nativas` | `importar_publicacoes_nativas` |
| 7 | `exportar_indexador_nativo` | `importar_indexador_nativo` |

Importe a configuração antes de personalizar o destino. Os arquivos de contas podem conter hashes, sementes TOTP e códigos de recuperação. Mantenha a permissão privada, guarde as cópias em local protegido e invalide ou reemita links de primeiro acesso conforme necessário. Nenhuma conta de uma instalação faz parte do projeto base.

Confira as contagens e as rotas da origem e do destino. Valide autores, datas, URLs, traduções, capas, PDFs, complementos, quiz, indexador e permissões com amostras reais antes de mudar o tráfego. Campos próprios de cada instalação e integrações externas merecem uma conferência no corte. O indexador incluído é bibliográfico e genérico.

O histórico anterior permanece disponível na [linha Wagtail](https://github.com/rmelojefferson/OwnPaper/tree/legacy/wagtail).
