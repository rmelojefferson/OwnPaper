from django.conf import settings
from django.urls import reverse

from .html import sanitizar_html
from .privacidade import consentimento
from .siteconfig import site_do_request
from .permissoes import GRUPO_AUTOR, GRUPO_OPERADOR, GRUPO_REVISOR, tem_papel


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
    if revisor:
        editorial.append(link("Submissões", "submissoes_painel", "submissao_detalhe"))
    if admin:
        editorial.extend([
            link("Comentários", "comentarios_painel", "comentario_moderar"),
            link("Páginas", "paginas", "pagina_nova", "pagina_editar"),
            link("Indexador", "indexador_painel"),
        ])
    grupos = [("Editorial", editorial)]

    if revisor or tem_papel(request.user, GRUPO_AUTOR):
        grupos.append(("Acervo", [
            link("Mídia", "midias", "midia_enviar", "midia_detalhe"),
            link("Categorias", "taxonomias", "taxonomia_nova", tipo="categoria"),
            link("Tags", "taxonomias", "taxonomia_nova", tipo="tag"),
            link("Perguntas do quiz", "quiz_catalogo", "quiz_pergunta", "quiz_pergunta_nova"),
        ]))
    if tem_papel(request.user, GRUPO_OPERADOR):
        comunicacao = [link("Contato", "contatos", "contato_detalhe")]
        if admin:
            comunicacao.append(link("Newsletter", "newsletter_painel", "newsletter_campanha_nova", "newsletter_campanha", "newsletter_importar"))
        grupos.append(("Comunicação", comunicacao))

    preferencias = [link("Minha conta", "conta")]
    if admin:
        grupos.append(("Operação", [
            link("Configurações do site", "configuracao", "config_lista", "config_novo", "config_item"),
            link("Privacidade", "pedidos_privacidade"),
            link("Estatísticas", "metricas"),
            link("Saúde operacional", "saude"),
            link("Backups", "backups"),
            link("Auditoria", "auditoria"),
        ]))
        preferencias.insert(0, link("Usuários", "usuarios", "usuario_novo", "usuario_editar"))
    grupos.append(("Preferências", preferencias))
    return [
        {"rotulo": rotulo, "links": links, "atual": any(item["atual"] for item in links)}
        for rotulo, links in grupos
    ]


def identidade(request):
    site = site_do_request(request)
    return {
        "site_config": site.configuracao,
        "menu_site": site.menu if not request.path.startswith(("/admin/", "/account/")) else (),
        "rodape_site": sanitizar_html(site.configuracao.rodape) if site.configuracao else "",
        "site_name": site.nome,
        "painel_nome": settings.OWNPAPER_SITE_NAME.strip() or "OwnPaper",
        "grupos_painel": _grupos_painel(request),
        "consentimento_cookies": consentimento(request),
        "editor_disponivel": settings.EDITOR_DISPONIVEL,
        "contato_ativo": settings.OWNPAPER_CONTATO_ATIVO,
        "newsletter_ativa": settings.OWNPAPER_NEWSLETTER_ATIVA,
        "submissoes_ativas": settings.OWNPAPER_SUBMISSOES_ATIVAS,
        "quiz_ativo": settings.OWNPAPER_QUIZ_ATIVO,
    }
