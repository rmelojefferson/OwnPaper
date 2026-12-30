# Inventário de dependências

A edição Django usa:

| Origem | Componentes |
| --- | --- |
| `requirements.native.txt` | Django, django-otp e django-two-factor-auth, Gunicorn, WhiteNoise, Psycopg, phonenumberslite, Pillow, nh3, Pypdf, xhtml2pdf e ColorAide |
| `editorial/frontend/package-lock.json` | Tiptap, ProseMirror, extensões do editor e esbuild |
| `Dockerfile.native` | Python, Node no estágio do editor, FFmpeg, librsvg e Pandoc |
| `compose.native.yaml` | PostgreSQL 16 em Alpine, os serviços OwnPaper e o Ollama no perfil opcional `seo` |
| `docs/requirements.txt` | MkDocs e Material for MkDocs |

Use o relatório da instalação para saber as versões efetivamente resolvidas:

~~~bash
docker compose -f compose.native.yaml --env-file .env.native exec web python -m pip freeze
npm --prefix editorial/frontend ls --all
~~~

A linha Wagtail usa `requirements.txt`. Consulte os [avisos de terceiros](https://github.com/rmelojefferson/OwnPaper/blob/main/THIRD_PARTY_NOTICES.md) para redistribuição.
