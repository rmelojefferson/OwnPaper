from functools import cached_property

from django.conf import settings
from django.db.models import Prefetch

from config.color_palette import COR_PRIMARIA_PADRAO, COR_SECUNDARIA_PADRAO, derive_palette

from .html import sanitizar_html
from .models import ArquivoMidia, ConfiguracaoSite, ItemMenu
from .padroes_site import CONFIRMACAO_SUBMISSOES, ORIENTACOES_SUBMISSOES


class SiteAtual:
    @cached_property
    def configuracao(self):
        return ConfiguracaoSite.objects.select_related(
            "logo_publico_claro", "logo_publico_escuro", "logo_publico_adaptavel", "apoio_pix_qr",
        ).filter(pk=1).first()

    @property
    def nome(self):
        return (self.configuracao.nome_site if self.configuracao else "") or settings.OWNPAPER_SITE_NAME

    @property
    def submissoes_orcid_obrigatorio(self):
        exigencia = getattr(self.configuracao, "submissoes_orcid_obrigatorio", None)
        return settings.OWNPAPER_SUBMISSOES_ORCID_OBRIGATORIO if exigencia is None else exigencia

    @property
    def submissoes_pares(self):
        return self.configuracao.submissoes_pares if self.configuracao else ConfiguracaoSite.Pares.MANUAL

    @property
    def submissoes_revisao_cega(self):
        return bool(self.configuracao and self.configuracao.submissoes_revisao_cega)

    @cached_property
    def textos_submissoes(self):
        paginas = self.configuracao.paginas_funcionais if self.configuracao else {}
        return {"orientacoes": ORIENTACOES_SUBMISSOES, **CONFIRMACAO_SUBMISSOES, **paginas.get("submissoes", {})}

    @cached_property
    def paleta(self):
        if self.configuracao is None:
            return derive_palette(COR_PRIMARIA_PADRAO, COR_SECUNDARIA_PADRAO)
        return derive_palette(
            self.configuracao.paleta_cor_1, self.configuracao.paleta_cor_2, sugerir_secundaria_legada=False,
        )

    @cached_property
    def menu(self):
        return (
            ItemMenu.objects.filter(ativo=True, pai__isnull=True)
            .prefetch_related(Prefetch("subitens", queryset=ItemMenu.objects.filter(ativo=True), to_attr="filhos_ativos"))
        )

    @cached_property
    def logos(self):
        logos = {
            tema: logo for tema in ("adaptavel", "claro", "escuro")
            if (logo := getattr(self.configuracao, f"logo_publico_{tema}", None))
            and logo.tipo == ArquivoMidia.Tipo.IMAGEM and logo.situacao == ArquivoMidia.Situacao.APROVADA
            and not logo.confidencial
        }
        adaptavel = logos.pop("adaptavel", None)
        if adaptavel and adaptavel.content_type == "image/png":
            return {"adaptavel": adaptavel}
        return logos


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
