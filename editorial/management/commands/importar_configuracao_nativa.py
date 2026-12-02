from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction
from django.forms.models import model_to_dict

from config.arquivo_migracao import ler_privado
from editorial.configuracao import ConfiguracaoForm, RedirectForm
from editorial.models import ConfiguracaoSite, Redirecionamento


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
                if ConfiguracaoSite.objects.exists() or Redirecionamento.objects.exists():
                    raise CommandError("O destino já contém configurações ou redirecionamentos.")
                config = ConfiguracaoSite(pk=1)
                form = ConfiguracaoForm({**model_to_dict(config), **dados["site"]}, instance=config)
                if not form.is_valid():
                    raise CommandError("Revise os campos da configuração: " + ", ".join(form.errors))
                form.save(commit=False).save(force_insert=True)
                for registro in dados["redirecionamentos"]:
                    regra = RedirectForm(registro)
                    if not regra.is_valid():
                        raise CommandError("Revise os campos do redirecionamento: " + ", ".join(regra.errors))
                    regra.save()
        except (OSError, ValueError, TypeError, KeyError, IntegrityError):
            raise CommandError("Confira a integridade do arquivo privado da configuração.") from None
        self.stdout.write(f"Configuração importada. Redirecionamentos: {len(dados['redirecionamentos'])}.")
