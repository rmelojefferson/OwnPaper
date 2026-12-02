from django.conf import settings
from django.contrib.sitemaps import Sitemap
from django.contrib.syndication.views import Feed
from django.http import HttpResponse
from django.urls import reverse
from django.views.decorators.http import require_safe

from .html import sanitizar_html
from .models import PaginaInstitucional
from .views import publicacoes_publicas
from .siteconfig import nome_site


@require_safe
def robots_txt(request):
    sitemap_url = settings.PUBLIC_BASE_URL + reverse("editorial:sitemap")
    return HttpResponse("\n".join([
        "User-agent: *", "Disallow: /admin/", "Disallow: /django-admin/", "Allow: /", "", f"Sitemap: {sitemap_url}", "",
    ]), content_type="text/plain; charset=utf-8")


class PublicacoesFeed(Feed):
    description = "Publicações mais recentes do site."

    def title(self):
        return nome_site()

    def link(self):
        return reverse("editorial:home")

    def items(self):
        return publicacoes_publicas()[:30]

    def item_title(self, item):
        return item.versao_publica.titulo

    def item_description(self, item):
        return sanitizar_html(item.versao_publica.resumo)

    def item_pubdate(self, item):
        return item.publicada_em


class PublicacoesSitemap(Sitemap):
    def items(self):
        return publicacoes_publicas()


class InstitucionalSitemap(Sitemap):
    def items(self):
        return PaginaInstitucional.objects.filter(versao_publica__isnull=False)

    def lastmod(self, item):
        return item.atualizada_em
