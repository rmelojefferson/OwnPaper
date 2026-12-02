from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError

from config.arquivo_migracao import ler_privado
from editorial.importacao import importar_paginas


class Command(BaseCommand):
    help = "Importa páginas institucionais simples preservando IDs, URLs e rascunhos."

    def add_arguments(self, parser):
        parser.add_argument("arquivo", type=Path)

    def handle(self, *args, **options):
        try:
            total = importar_paginas(ler_privado(options["arquivo"]))
        except ValidationError as erro:
            raise CommandError(" ".join(erro.messages)) from None
        except (OSError, ValueError, TypeError, KeyError, IntegrityError):
            raise CommandError("Confira o arquivo privado e importe as contas antes das páginas.") from None
        self.stdout.write(f"Páginas importadas: {total}.")
