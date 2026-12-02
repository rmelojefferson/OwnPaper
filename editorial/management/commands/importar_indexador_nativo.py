from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError

from config.arquivo_migracao import ler_privado
from editorial.importacao import importar_indexador


class Command(BaseCommand):
    help = "Importa os registros originais do indexador preservando IDs e slugs."

    def add_arguments(self, parser):
        parser.add_argument("arquivo", type=Path)

    def handle(self, *args, **options):
        try:
            total = importar_indexador(ler_privado(options["arquivo"]))
        except ValidationError as erro:
            raise CommandError(" ".join(erro.messages)) from None
        except IntegrityError:
            raise CommandError("Conflito de IDs, slugs ou DOIs. Nenhum registro foi importado.") from None
        except (OSError, ValueError, TypeError, KeyError):
            raise CommandError("Confira a origem e o formato do arquivo de migração.") from None
        self.stdout.write(f"Registros importados: {total}.")
