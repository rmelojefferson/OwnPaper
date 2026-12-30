from django.conf import settings
from django.urls import reverse
from django.utils.html import format_html

from .html import sanitizar_html
from .leitores import leitor_atual
from .models import PaginaInstitucional
from .privacidade import consentimento
from .oauth_leitor import provedores_habilitados
from .siteconfig import site_do_request
from .permissoes import GRUPO_AUTOR, GRUPO_OPERADOR, GRUPO_REVISOR, pode_tratar_submissoes, tem_papel


def _grupos_painel(request):
    rota = request.resolver_match
    if rota is None or rota.namespace != "editorial" or not request.path_info.startswith("/admin/"):
        return ()

    def link(rotulo, destino, *rotas, tipo=None):
        atual = rota.url_name in (destino, *rotas) and (tipo is None or rota.kwargs.get("tipo") == tipo)
        url = reverse("editorial:" + destino, kwargs={"tipo": tipo} if tipo else None)
        return {"rotulo": rotulo, "url": url, "atual": atual}

    admin = request.user.is_superuser
    revisor = tem_papel(request.user, GRUPO_REVISOR)
    editorial = [link("Publicações", "lista_painel", "criar_publicacao", "editar_publicacao", "detalhe_painel")]
    if pode_tratar_submissoes(request.user):
        editorial.append(link("Submissões", "submissoes_painel", "submissao_detalhe"))
    if admin:
        editorial.extend([
            link("Comentários", "comentarios_painel", "comentario_moderar"),
            link("Páginas", "paginas", "pagina_nova", "pagina_editar"),
            link("Indexador", "indexador_painel", "indexador_novo", "indexador_editar"),
        ])
    grupos = [("Editorial", editorial)]

    if revisor or tem_papel(request.user, GRUPO_AUTOR):
        grupos.append(("Acervo", [
            link("Mídia", "midias", "midia_enviar", "midia_detalhe"),
            link("Categorias", "taxonomias", "taxonomia_nova", tipo="categoria"),
            link("Tags", "taxonomias", "taxonomia_nova", tipo="tag"),
            link("Perguntas do quiz", "quiz_catalogo", "quiz_pergunta", "quiz_pergunta_nova", "quiz_pergunta_editar"),
        ]))
    if tem_papel(request.user, GRUPO_OPERADOR):
        comunicacao = [link("Contato", "contatos", "contato_detalhe")]
        if admin:
            comunicacao.append(link("Newsletter", "newsletter_painel", "newsletter_campanha_nova", "newsletter_campanha", "newsletter_importar"))
        grupos.append(("Comunicação", comunicacao))

    if admin:
        grupos.append(("Operação", [
            link("Configurações do site", "configuracao", "config_home", "config_submissoes", "config_lista", "config_novo", "config_item"),
            link("Privacidade", "pedidos_privacidade"),
            link("Estatísticas", "metricas"),
            link("Saúde operacional", "saude"),
            link("Backups", "backups"),
            link("Auditoria", "auditoria"),
        ]))
    return [
        {"rotulo": rotulo, "links": links, "atual": any(item["atual"] for item in links)}
        for rotulo, links in grupos
    ]


def identidade(request):
    site = site_do_request(request)
    publico = not request.path.startswith(("/admin/", "/account/"))
    paginas_rodape = PaginaInstitucional.objects.select_related("versao_publica").filter(
        caminho="sobre", versao_publica__isnull=False,
    ) if publico else ()
    retorno_leitor = request.path
    if request.path.startswith("/leitor/"):
        retorno_leitor = ""
    elif request.resolver_match and request.resolver_match.url_name in ("quiz_historico", "quiz_sessao"):
        retorno_leitor = reverse("editorial:quiz_estudo")
    url_privacidade = reverse("editorial:privacidade_publica")
    rodape = sanitizar_html(site.configuracao.rodape) if site.configuracao else ""
    rodape = rodape.lstrip().removeprefix(str(format_html("<p>{}</p>", site.nome)))
    return {
        "site_config": site.configuracao,
        "paleta_site": site.paleta if publico else None,
        "menu_site": site.menu if publico else (),
        "logos_publicos": site.logos if publico else {},
        "rodape_site": rodape,
        "paginas_rodape": paginas_rodape,
        "pagina_cookies_url": url_privacidade + "#politica-cookies",
        "pagina_privacidade_url": url_privacidade,
        "site_name": site.nome,
        "painel_nome": settings.OWNPAPER_SITE_NAME.strip() or "OwnPaper",
        "grupos_painel": _grupos_painel(request),
        "consentimento_cookies": consentimento(request),
        "editor_disponivel": settings.EDITOR_DISPONIVEL,
        "contato_ativo": settings.OWNPAPER_CONTATO_ATIVO,
        "newsletter_ativa": settings.OWNPAPER_NEWSLETTER_ATIVA,
        "submissoes_ativas": settings.OWNPAPER_SUBMISSOES_ATIVAS,
        "quiz_ativo": settings.OWNPAPER_QUIZ_ATIVO,
        "estatisticas_publicas": settings.OWNPAPER_ANALYTICS_ATIVO,
        "turnstile_site_key": settings.OWNPAPER_TURNSTILE_SITE_KEY,
        "provedores_leitor": provedores_habilitados() if publico else {},
        "leitor_cabecalho": leitor_atual(request) if publico else None,
        "retorno_leitor": retorno_leitor,
    }
