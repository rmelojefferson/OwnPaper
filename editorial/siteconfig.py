from functools import cached_property

from django.conf import settings
from django.db.models import Prefetch

from .html import sanitizar_html
from .models import ConfiguracaoSite, ItemMenu


class SiteAtual:
    @cached_property
    def configuracao(self):
        return ConfiguracaoSite.objects.filter(pk=1).first()

    @property
    def nome(self):
        return (self.configuracao.nome_site if self.configuracao else "") or settings.OWNPAPER_SITE_NAME

    @cached_property
    def menu(self):
        return (
            ItemMenu.objects.filter(ativo=True, pai__isnull=True)
            .prefetch_related(Prefetch("subitens", queryset=ItemMenu.objects.filter(ativo=True), to_attr="filhos_ativos"))
        )


def nome_site():
    return SiteAtual().nome


def site_do_request(request):
    if not hasattr(request, "ownpaper_site"):
        request.ownpaper_site = SiteAtual()
    return request.ownpaper_site


def pagina_funcional(request, tipo):
    config = site_do_request(request).configuracao
    pagina = config.paginas_funcionais.get(tipo, {}) if config else {}
    return {**pagina, "introducao": sanitizar_html(pagina.get("introducao", ""))}
