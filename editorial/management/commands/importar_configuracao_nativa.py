from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.forms.models import model_to_dict

from config.arquivo_migracao import ler_privado
from editorial.configuracao import ConfiguracaoForm, RedirectForm
from editorial.html import sanitizar_html
from editorial.home import HomeForm
from editorial.models import ConfiguracaoSite, Redirecionamento


def _paginas_funcionais(registros):
    comuns = {"titulo", "seo_titulo", "seo_descricao", "introducao"}
    extras = {
        "publicacoes": set(), "contato": {"mensagem_sucesso", "email_destino"},
        "newsletter": {"mensagem_sucesso"}, "indexador": {"mensagem_sem_resultados", "itens_por_pagina"},
        "quiz": {"itens_por_sessao"},
    }
    paginas = {}
    for tipo, dados in registros.items():
        campos = comuns | extras[tipo]
        pagina = {campo: dados[campo] for campo in campos if campo in dados}
        pagina["id_legado"] = int(dados["id_legado"])
        for campo, valor in pagina.items():
            if campo.startswith("itens_por_") or campo == "id_legado":
                if type(valor) is not int or valor < 1 or (campo != "id_legado" and valor > 100):
                    raise ValidationError("Quantidade inválida na configuração de uma página.")
            elif not isinstance(valor, str):
                raise ValidationError("Texto inválido na configuração de uma página.")
        if pagina.get("email_destino"):
            validate_email(pagina["email_destino"])
        pagina["introducao"] = sanitizar_html(pagina.get("introducao", ""))
        paginas[tipo] = pagina
    return paginas


class Command(BaseCommand):
    help = "Importa a identidade compatível e os redirecionamentos em uma instalação nova."

    def add_arguments(self, parser):
        parser.add_argument("arquivo", type=Path)

    def handle(self, *args, **options):
        try:
            dados = ler_privado(options["arquivo"])
            if dados.get("formato") != "ownpaper-configuracao-v1":
                raise CommandError("Formato de configuração desconhecido.")
            with transaction.atomic():
                padrao = ConfiguracaoSite(pk=1)
                existente = ConfiguracaoSite.objects.select_for_update().filter(pk=1).first()
                if Redirecionamento.objects.exists() or (
                    existente and (model_to_dict(existente) != model_to_dict(padrao) or existente.itens_home.exists())
                ):
                    raise CommandError("O destino já contém configurações ou redirecionamentos.")
                config = existente or padrao
                preferencias = {**model_to_dict(config), **dados["site"]}
                for meio in ("pix", "bitcoin", "ethereum", "link"):
                    campo = f"apoio_{meio}"
                    if f"{campo}_ativo" not in dados["site"]:
                        preferencias[f"{campo}_ativo"] = bool(preferencias[campo])
                form = ConfiguracaoForm(preferencias, instance=config)
                if not form.is_valid():
                    raise CommandError("Revise os campos da configuração: " + ", ".join(form.errors))
                config = form.save(commit=False)
                home = HomeForm({**model_to_dict(config), **dados["site"]}, instance=config)
                if not home.is_valid():
                    raise CommandError("Revise os campos da página inicial: " + ", ".join(home.errors))
                config = home.save(commit=False)
                config.paginas_funcionais = _paginas_funcionais(dados.get("paginas_funcionais", {}))
                config.save(force_insert=existente is None)
                for registro in dados["redirecionamentos"]:
                    regra = RedirectForm(registro)
                    if not regra.is_valid():
                        raise CommandError("Revise os campos do redirecionamento: " + ", ".join(regra.errors))
                    regra.save()
        except (OSError, ValueError, TypeError, KeyError, AttributeError, IntegrityError, ValidationError):
            raise CommandError("Confira a integridade do arquivo privado da configuração.") from None
        self.stdout.write(f"Configuração importada. Redirecionamentos: {len(dados['redirecionamentos'])}.")
