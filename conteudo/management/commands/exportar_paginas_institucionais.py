import re
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from wagtail.models import Site
from wagtail.rich_text import expand_db_html

from config.arquivo_migracao import gravar_privado, id_midia_legada
from conteudo.models import PaginaInstitucionalPage


def _html(campo, pagina_pk):
    bruto = campo.source if hasattr(campo, "source") else str(campo or "")
    if re.search(r"<(?:img|embed|iframe|picture|video|audio)\b|\blinktype=[\"']document[\"']", bruto, re.I):
        raise CommandError(f"A página {pagina_pk} referencia mídia. A exportação aguarda o migrador de mídia.")
    return expand_db_html(bruto)


def _versao(pagina, usuario_id, criada_em):
    if pagina.traducoes:
        raise CommandError(f"A página {pagina.pk} tem traduções. A exportação aguarda o migrador de idiomas.")
    return {
        "titulo": pagina.title,
        "resumo": _html(pagina.resumo, pagina.pk),
        "corpo": _html(pagina.corpo, pagina.pk),
        "imagem_capa_id": id_midia_legada("imagem", pagina.imagem_capa_id),
        "seo_titulo": pagina.seo_title,
        "seo_descricao": pagina.search_description,
        "criada_por_id": usuario_id,
        "criada_em": criada_em,
    }


class Command(BaseCommand):
    help = "Exporta páginas institucionais simples com URL, estado e duas versões."

    def add_arguments(self, parser):
        parser.add_argument("arquivo", type=Path)
        parser.add_argument("--site-id", type=int)

    def handle(self, *args, **options):
        registros = []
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

            paginas = PaginaInstitucionalPage.objects.descendant_of(site.root_page).order_by("path")
            for pagina in paginas:
                if pagina.get_view_restrictions().exists():
                    raise CommandError(f"A página {pagina.pk} tem regras de acesso que precisam ser migradas.")
                caminho = pagina.url_path[len(site.root_page.url_path):].strip("/")
                revisao = pagina.get_latest_revision()
                atual = revisao.as_object() if revisao and pagina.has_unpublished_changes else pagina
                data = pagina.last_published_at or pagina.latest_revision_created_at
                usuario = revisao.user_id if revisao else pagina.owner_id
                registros.append({
                    "id": pagina.pk,
                    "caminho": caminho,
                    "atual": _versao(atual, usuario, revisao.created_at if revisao else data),
                    "publica": _versao(pagina, pagina.owner_id, data) if pagina.live else None,
                    "atualizada_em": data,
                })
        gravar_privado(options["arquivo"], {"formato": "ownpaper-institucional-v1", "paginas": registros})
        self.stdout.write(f"Páginas exportadas: {len(registros)}.")
