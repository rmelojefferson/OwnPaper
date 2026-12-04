import re
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.models import Q
from django.utils.html import escape
from wagtail.models import Site
from wagtail.rich_text import expand_db_html

from config.arquivo_migracao import gravar_privado, id_midia_legada
from conteudo.midia_migracao import migrar_html
from conteudo.models import (
    Categoria, DuvidaQuizPublicacao, PerguntaQuizCatalogo, PublicacaoPage, QuizEstudoPage, QuizRespostaUsuario, QuizSessaoUsuario,
    TagPublicacao, UsuarioComentario,
)
from conteudo.views import formatar_referencia_pdf

ESTADOS = {
    "rascunho": "rascunho", "em_revisao": "em_revisao", "ajustes_solicitados": "ajustes",
    "rejeitado": "rejeitada", "agendado": "agendada", "publicado": "publicada", "aprovado": "aprovada",
}
APROVACAO = {"pendente": "pendente", "aprovado": "aprovada", "rejeitado": "rejeitada"}
AUTORIA = {"pendente": "pendente", "confirmado": "confirmada", "rejeitado": "rejeitada"}


def _erro(pagina, recurso):
    raise CommandError(f"A publicação {pagina.pk} usa {recurso}, que requer migração adicional.")


def _selecao_home(home, ids_publicacoes):
    itens = []
    for tipo, atributo in (("carrossel", "itens_carrossel_home"), ("destaque", "itens_destaque_home")):
        selecao = getattr(home, atributo, None)
        if selecao is None:
            continue
        vistos = set()
        for ordem, item in enumerate(selecao.all()):
            if item.publicacao_id in ids_publicacoes and item.publicacao_id not in vistos:
                vistos.add(item.publicacao_id)
                itens.append({
                    "tipo": tipo, "publicacao_id": item.publicacao_id, "ordem": ordem,
                    "imagem_id": id_midia_legada("imagem", getattr(item, "imagem_id", None)),
                })
    return itens


def _html(campo, pagina):
    bruto = campo.source if hasattr(campo, "source") else str(campo or "")
    if re.search(r"<(?:img|embed|iframe|picture|video|audio)\b|\blinktype=[\"']document[\"']", bruto, re.I):
        _erro(pagina, "mídia no texto")
    return expand_db_html(bruto)


def _complementos(pagina):
    saida = []
    for ordem, nota in enumerate(pagina.notas_rodape.all(), 1):
        saida.append({
            "tipo": "n", "titulo": "", "marcadores": [x.casefold() for x in nota.marcadores_lista] or [str(ordem)],
            "texto": _html(nota.conteudo, pagina), "url": "",
        })
    for referencia in pagina.referencias.all():
        texto = formatar_referencia_pdf(referencia)
        if referencia.observacoes:
            texto += "\n\n" + referencia.observacoes
        saida.append({
            "tipo": "r", "titulo": referencia.titulo_obra,
            "marcadores": [x.casefold() for x in referencia.marcadores_lista],
            "texto": "<p>" + str(escape(texto)).replace("\n", "<br>") + "</p>",
            "url": referencia.url,
        })
    return saida


def _versao(pagina, autor_id, criada_em):
    if pagina.midias_embed.exists() or pagina.imagens_publicacao.exists():
        _erro(pagina, "mídia incorporada com marcadores")
    if pagina.traducoes:
        _erro(pagina, "traduções legadas fora das versões manuais")
    autorias = list(pagina.autores_publicacao.all())
    anexos = set()
    complementos = _complementos(pagina)
    notas_outros_idiomas = {
        (nota.idioma_codigo_normalizado, nota.marcador_normalizado.casefold()): _html(nota.conteudo, pagina)
        for nota in pagina.notas_rodape_idiomas.all()
    }
    idiomas = []
    for item in pagina.idiomas_manuscritos.all():
        codigo = item.idioma_codigo_normalizado
        notas = []
        for nota in complementos:
            traduzida = dict(nota)
            if nota["tipo"] == "n":
                for marcador in nota["marcadores"]:
                    conteudo = notas_outros_idiomas.get((codigo, marcador))
                    if conteudo:
                        traduzida["texto"] = conteudo
                        break
            notas.append(traduzida)
        idiomas.append({
            "codigo": codigo, "rotulo": item.idioma_rotulo_exibicao,
            "titulo": item.title, "resumo": _html(item.resumo, pagina), "corpo": migrar_html(item.corpo, anexos, pagina.pk),
            "seo_titulo": item.seo_title, "seo_descricao": item.search_description,
            "palavras_chave": item.palavras_chave, "complementos": notas,
        })
    return {
        "titulo": pagina.title, "resumo": _html(pagina.resumo, pagina), "corpo": migrar_html(pagina.corpo, anexos, pagina.pk),
        "seo_titulo": pagina.seo_title, "seo_descricao": pagina.search_description,
        "data_editorial": pagina.data_publicacao, "palavras_chave": pagina.palavras_chave,
        "criada_por_id": autor_id, "criada_em": criada_em,
        "comentarios_habilitados": pagina.comentarios_habilitados, "quiz_habilitado": pagina.quiz_habilitado,
        "categoria_id": pagina.categoria_principal_id,
        "imagem_capa_id": id_midia_legada("imagem", pagina.imagem_capa_id)
        or id_midia_legada("pendente", pagina.imagem_capa_pendente_id),
        "anexos": sorted(anexos),
        "autor_id": next((a.autor_id for a in autorias if a.confirmacao_status == "confirmado"), None),
        "autorias": [
            {
                "autor_id": item.autor_id,
                "estado": AUTORIA[item.confirmacao_status],
                "ordem": ordem,
                "atribuida_por_id": item.atribuido_por_id,
                "decidida_por_id": item.confirmado_por_id or item.rejeitado_por_id,
                "decidida_em": item.confirmado_em or item.rejeitado_em,
            }
            for ordem, item in enumerate(autorias)
        ],
        "tags": [tag.pk for tag in pagina.tags.all()],
        "perguntas": [vinculo.pergunta_id for vinculo in pagina.quiz_perguntas_reutilizaveis.all()],
        "complementos": complementos, "idiomas": idiomas,
    }


def _taxonomias(modelo, campo_nome):
    return [
        {
            "id": item.pk, "nome": getattr(item, campo_nome), "slug": item.slug,
            "descricao": getattr(item, "descricao", ""), "situacao": APROVACAO[item.aprovacao_status],
            "criada_por_id": item.criado_por_id,
        }
        for item in modelo.objects.order_by("pk")
    ]


def _catalogo():
    return [
        {
            "id": item.pk, "enunciado": item.pergunta, "explicacao": item.explicacao,
            "categoria_id": item.categoria_editorial_id, "tags": [tag.pk for tag in item.tags_editoriais.all()],
            "ativa": item.ativa, "exigir_todas_corretas": item.exigir_todas_corretas,
            "estado": APROVACAO[item.aprovacao_status], "criada_por_id": item.criado_por_id,
            "decidida_por_id": item.aprovado_por_id, "decidida_em": item.aprovado_em,
            "criada_em": item.criado_em, "atualizada_em": item.atualizado_em,
            "opcoes": [
                {"id": opcao.pk, "texto": opcao.texto, "correta": opcao.correta, "ordem": ordem}
                for ordem, opcao in enumerate(item.opcoes.all())
            ],
        }
        for item in PerguntaQuizCatalogo.objects.prefetch_related("opcoes", "tags_editoriais").order_by("pk")
    ]


def _registro(pagina, raiz):
    if pagina.get_view_restrictions().exists():
        _erro(pagina, "restrições de acesso")
    if pagina.url_path[len(raiz.url_path):].strip("/") != f"publicacoes/{pagina.slug}":
        _erro(pagina, "um caminho fora de /publicacoes/")
    ultimo = pagina.get_latest_revision()
    atual = ultimo.as_object() if ultimo and pagina.has_unpublished_changes else pagina
    publicada = pagina.publicado_em or pagina.first_published_at if pagina.live else None
    data = pagina.latest_revision_created_at or publicada
    autor = ultimo.user_id if ultimo else pagina.owner_id
    return {
        "id": pagina.pk, "slug": pagina.slug, "responsavel_id": pagina.owner_id,
        "estado": ESTADOS[pagina.status_editorial], "publicada_em": publicada,
        "programada_para": pagina.go_live_at if pagina.status_editorial == "agendado" else None,
        "atualizada_em": data,
        "atual": _versao(atual, autor, data),
        "publica": _versao(pagina, pagina.publicado_por_id or pagina.owner_id, publicada) if pagina.live else None,
        "revisoes": list(pagina.revisoes.values(
            "id", "revisor_id", "atribuido_por_id", "decisao", "observacoes", "concluido_em",
        )),
        "comentarios": list(pagina.comentarios_publicacao.order_by("pk").values(
            "id", "usuario_id", "comentario_pai_id", "texto", "status", "criado_em", "atualizado_em",
            "sinalizado_conteudo", "editado_pela_moderacao", "editado_moderacao_em",
        )),
        "avaliacoes": list(pagina.avaliacoes_publicacao.order_by("pk").values(
            "id", "valor_meio", "criado_em",
        )),
        "comentarios_revisao": list(pagina.comentarios_revisao.order_by("pk").values(
            "id", "revisao_id", "criado_por_id", "trecho", "contexto_antes", "contexto_depois", "sugestao",
            "comentario", "resolvido", "resolvido_em", "resolvido_por_id", "criado_em",
        )),
    }


def _historico_quiz(publicacoes, estudos):
    sessoes = QuizSessaoUsuario.objects.filter(Q(pagina_id__in=estudos) | Q(pagina=None))
    respostas = QuizRespostaUsuario.objects.filter(Q(publicacao_id__in=publicacoes) | Q(publicacao=None))
    duvidas = DuvidaQuizPublicacao.objects.filter(publicacao_id__in=publicacoes)
    grupos = (
        ("sessao", sessoes, "criado_em", (
            "pagina_id", "respondidas", "corretas", "erradas", "puladas", "consideradas",
            "media_percentual", "detalhes", "finalizado_em",
        )),
        ("resposta", respostas, "ultima_respondida_em", (
            "publicacao_id", "pergunta_catalogo_id", "ultima_correta", "selecionadas",
        )),
        ("duvida", duvidas, "criado_em", (
            "publicacao_id", "pergunta_catalogo_id", "mensagem", "permitir_publicacao_comentarios",
            "status", "resposta", "respondido_por_id", "respondido_em", "comentario_pergunta_publicado_id",
            "comentario_resposta_publicado_id", "publicado_como_comentario_em", "atualizado_em",
        )),
    )
    historico = []
    for tipo, queryset, campo_data, campos in grupos:
        for item in queryset.order_by("pk").values("pk", "usuario_id", campo_data, *campos).iterator():
            historico.append({
                "tipo": tipo, "id_legado": item.pop("pk"), "leitor_id": item.pop("usuario_id"),
                "registrado_em": item.pop(campo_data), "publicacao_id": item.pop("publicacao_id", None),
                "pergunta_id": item.pop("pergunta_catalogo_id", None), "dados": item,
            })
    return historico


class Command(BaseCommand):
    help = "Exporta publicações compatíveis, categorias, tags e catálogo de quiz."

    def add_arguments(self, parser):
        parser.add_argument("arquivo", type=Path)
        parser.add_argument("--site-id", type=int)

    def handle(self, *args, **options):
        with transaction.atomic():
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            sites = Site.objects.select_related("root_page")
            site_id = options.get("site_id")
            try:
                site = sites.get(pk=site_id) if site_id else sites.get(is_default_site=True)
            except Site.DoesNotExist:
                raise CommandError("Indique um site válido com --site-id.") from None
            estudos = QuizEstudoPage.objects.descendant_of(site.root_page)
            paginas = PublicacaoPage.objects.descendant_of(site.root_page).order_by("path")
            publicacoes = [_registro(pagina, site.root_page) for pagina in paginas]
            historico_quiz = _historico_quiz([pagina["id"] for pagina in publicacoes], estudos)
            autores_comentarios = {item["usuario_id"] for artigo in publicacoes for item in artigo["comentarios"]}
            leitores = UsuarioComentario.objects.order_by("pk")
            if sites.count() > 1:
                leitores = leitores.filter(pk__in=autores_comentarios | {item["leitor_id"] for item in historico_quiz})
            dados = {
                "formato": "ownpaper-publicacoes-v1",
                "categorias": _taxonomias(Categoria, "nome"),
                "tags": _taxonomias(TagPublicacao, "name"),
                "quiz": _catalogo(),
                "quiz_historico": historico_quiz,
                "leitores": list(leitores.values("id", "nome", "username", "email", "orcid", "verificado_em", "criado_em")),
                "publicacoes": publicacoes,
                "itens_home": _selecao_home(site.root_page.specific, {pagina["id"] for pagina in publicacoes}),
            }
        gravar_privado(options["arquivo"], dados)
        self.stdout.write(f"Publicações exportadas: {len(dados['publicacoes'])}.")
