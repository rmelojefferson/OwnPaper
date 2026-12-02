from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError

from config.arquivo_migracao import ler_privado
from editorial.importacao import importar_publicacoes


class Command(BaseCommand):
    help = "Importa publicações, categorias, tags e catálogo de quiz em um banco novo."

    def add_arguments(self, parser):
        parser.add_argument("arquivo", type=Path)

    def handle(self, *args, **options):
        try:
            total = importar_publicacoes(ler_privado(options["arquivo"]))
        except ValidationError as erro:
            raise CommandError(" ".join(erro.messages)) from None
        except (OSError, ValueError, TypeError, KeyError, IntegrityError):
            raise CommandError("Confira a integridade do arquivo privado e a importação inicial de contas.") from None
        self.stdout.write(f"Publicações importadas: {total}.")
