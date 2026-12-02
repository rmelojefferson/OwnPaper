from django.conf import settings

from .html import sanitizar_html
from .privacidade import consentimento
from .siteconfig import site_do_request
from .permissoes import GRUPO_AUTOR, GRUPO_OPERADOR, GRUPO_REVISOR, tem_papel


def identidade(request):
    site = site_do_request(request)
    return {
        "site_config": site.configuracao,
        "menu_site": site.menu if not request.path.startswith(("/admin/", "/account/")) else (),
        "rodape_site": sanitizar_html(site.configuracao.rodape) if site.configuracao else "",
        "site_name": site.nome,
        "consentimento_cookies": consentimento(request),
        "editor_disponivel": settings.EDITOR_DISPONIVEL,
        "contato_ativo": settings.OWNPAPER_CONTATO_ATIVO,
        "newsletter_ativa": settings.OWNPAPER_NEWSLETTER_ATIVA,
        "submissoes_ativas": settings.OWNPAPER_SUBMISSOES_ATIVAS,
        "quiz_ativo": settings.OWNPAPER_QUIZ_ATIVO,
        "nav_submissoes": request.path.startswith("/admin/") and tem_papel(request.user, GRUPO_REVISOR),
        "nav_contato": request.path.startswith("/admin/") and tem_papel(request.user, GRUPO_OPERADOR),
        "nav_taxonomias": (
            request.path.startswith("/admin/")
            and (tem_papel(request.user, GRUPO_AUTOR) or tem_papel(request.user, GRUPO_REVISOR))
        ),
    }
