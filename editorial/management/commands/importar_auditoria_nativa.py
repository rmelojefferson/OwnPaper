from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError

from config.arquivo_migracao import ler_privado
from editorial.importacao import importar_auditoria


class Command(BaseCommand):
    help = "Importa a cadeia intacta para a auditoria de um banco novo."

    def add_arguments(self, parser):
        parser.add_argument("arquivo", type=Path)

    def handle(self, *args, **options):
        try:
            total = importar_auditoria(ler_privado(options["arquivo"]))
        except ValidationError as erro:
            raise CommandError(" ".join(erro.messages)) from None
        except (OSError, ValueError, TypeError, KeyError, IntegrityError):
            raise CommandError("Confira o arquivo privado e importe as contas antes da auditoria.") from None
        self.stdout.write(f"Registros importados: {total}.")
