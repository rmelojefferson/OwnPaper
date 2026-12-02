from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.serializers.base import DeserializationError
from django.db import IntegrityError

from config.arquivo_migracao import ler_privado
from editorial.importacao import importar_contas


class Command(BaseCommand):
    help = "Importa um arquivo privado de contas do OwnPaper em um banco novo."

    def add_arguments(self, parser):
        parser.add_argument("arquivo", type=Path)

    def handle(self, *args, **options):
        try:
            total = importar_contas(ler_privado(options["arquivo"]))
        except ValidationError as erro:
            raise CommandError(" ".join(erro.messages)) from None
        except (OSError, ValueError, TypeError, KeyError, IntegrityError, DeserializationError):
            raise CommandError("Importação interrompida. Confira a origem e o formato do arquivo.") from None
        self.stdout.write(f"Contas importadas: {total}.")
