from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils.html import format_html, linebreaks
from wagtail.contrib.redirects.models import Redirect
from wagtail.models import Site
from wagtail.rich_text import expand_db_html

from config.arquivo_migracao import gravar_privado
from conteudo.models import ConfiguracaoSite, ContatoPage, IndexadorPage, NewsletterPage, PublicacoesIndexPage, QuizEstudoPage


def _paginas_funcionais(site):
    tipos = {
        "publicacoes": (PublicacoesIndexPage, ()),
        "contato": (ContatoPage, ("mensagem_sucesso", "email_destino")),
        "newsletter": (NewsletterPage, ("mensagem_sucesso",)),
        "indexador": (IndexadorPage, ("mensagem_sem_resultados", "itens_por_pagina")),
        "quiz": (QuizEstudoPage, ("itens_por_sessao",)),
    }
    resultado = {}
    for tipo, (modelo, campos) in tipos.items():
        paginas = list(modelo.objects.descendant_of(site.root_page).live()[:2])
        if not paginas:
            continue
        if len(paginas) > 1 or paginas[0].get_view_restrictions().exists():
            raise CommandError(f"Revise as páginas ou restrições de acesso de {tipo} antes de importar.")
        pagina = paginas[0]
        caminho = pagina.url_path[len(site.root_page.url_path):].strip("/")
        if caminho != tipo:
            raise CommandError(f"A página de {tipo} usa um caminho personalizado que requer migração adicional.")
        origem = pagina.introducao
        resultado[tipo] = {
            "id_legado": pagina.pk, "titulo": pagina.title,
            "seo_titulo": pagina.seo_title, "seo_descricao": pagina.search_description,
            "introducao": expand_db_html(getattr(origem, "source", origem) or ""),
            **{campo: getattr(pagina, campo) for campo in campos},
        }
    return resultado


def _configuracao(site):
    home = site.root_page.specific
    config = ConfiguracaoSite.objects.filter(site=site).first()
    dados = {
        "nome_site": (config.nome_site if config else "") or site.site_name,
        "titulo_home": home.title,
        "home_quantidade": getattr(home, "quantidade_ultimas_publicacoes_home", 12),
    }
    campos_home = {
        "home_recentes": "mostrar_ultimas_publicacoes_home",
        "home_recentes_titulo": "titulo_ultimas_publicacoes_home",
        "home_itens_por_pagina": "itens_por_pagina_ultimas_home",
        "home_carrossel": "mostrar_carrossel_home",
        "home_carrossel_titulo": "titulo_carrossel_home",
        "home_carrossel_quantidade": "quantidade_itens_carrossel_home",
        "home_carrossel_intervalo": "tempo_transicao_carrossel_home",
        "home_destaques": "mostrar_destaques_home",
        "home_destaques_titulo": "titulo_destaques_home",
    }
    dados.update({campo: getattr(home, origem) for campo, origem in campos_home.items() if hasattr(home, origem)})
    if config:
        rodape = str(linebreaks(config.texto_rodape, autoescape=True))
        apoio = config.doacoes_descricao
        if config.copyright_texto:
            rodape += str(format_html("<p>{}</p>", config.copyright_texto))
        dados.update(
            descricao_seo=config.descricao_padrao,
            paleta_cor_1=config.paleta_cor_1,
            paleta_cor_2=config.paleta_cor_2,
            tema_padrao_site=config.tema_padrao_site,
            rodape=rodape,
            modo_manutencao=config.modo_manutencao_ativo,
            mensagem_manutencao=config.modo_manutencao_mensagem,
            apoio_ativo=config.doacoes_ativas,
            apoio_texto=expand_db_html(getattr(apoio, "source", apoio) or ""),
            apoio_pix=config.doacoes_pix_chave if config.doacoes_pix_ativo else "",
            apoio_bitcoin=config.doacoes_bitcoin_endereco if config.doacoes_bitcoin_ativo else "",
            apoio_ethereum=config.doacoes_ethereum_endereco if config.doacoes_ethereum_ativo else "",
            apoio_link=config.doacoes_link_externo,
        )
    return dados


def _redirecionamentos(site):
    regras = {}
    redirecionamentos = Redirect.get_for_site(site).select_related("redirect_page")
    for item in sorted(redirecionamentos, key=lambda regra: regra.site_id is not None):
        destino = item.link or ""
        if destino.startswith(site.root_url + "/"):
            destino = destino[len(site.root_url):]
        origem = item.old_path.rstrip("/") or "/"
        caminhos = (origem, origem + "/") if origem != "/" and "?" not in origem else (origem,)
        for caminho in caminhos:
            regras[caminho] = {"origem": caminho, "destino": destino, "permanente": item.is_permanent}
    return list(regras.values())


class Command(BaseCommand):
    help = "Exporta os campos de identidade compatíveis e os redirecionamentos de um site."

    def add_arguments(self, parser):
        parser.add_argument("arquivo", type=Path)
        parser.add_argument("--site-id", type=int)

    def handle(self, *args, **options):
        with transaction.atomic():
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            sites = Site.objects.select_related("root_page")
            try:
                site = sites.get(pk=options["site_id"]) if options["site_id"] else sites.get(is_default_site=True)
            except Site.DoesNotExist:
                raise CommandError("Indique um site válido com --site-id.") from None
            dados = {
                "formato": "ownpaper-configuracao-v1", "site": _configuracao(site),
                "redirecionamentos": _redirecionamentos(site),
                "paginas_funcionais": _paginas_funcionais(site),
            }
        gravar_privado(options["arquivo"], dados)
        self.stdout.write(f"Configuração exportada. Redirecionamentos: {len(dados['redirecionamentos'])}.")
