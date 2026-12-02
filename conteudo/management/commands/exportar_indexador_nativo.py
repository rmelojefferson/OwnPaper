from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import connection, transaction

from config.arquivo_migracao import gravar_privado
from conteudo.models import RegistroIndexador, RegistroIndexadorAutor


class Command(BaseCommand):
    help = "Exporta registros e autores do indexador original para migração."

    def add_arguments(self, parser):
        parser.add_argument("arquivo", type=Path)

    def handle(self, *args, **options):
        with transaction.atomic():
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            registros = list(RegistroIndexador.objects.order_by("pk").values())
            autores = list(RegistroIndexadorAutor.objects.order_by("pk").values())
        gravar_privado(options["arquivo"], {
            "formato": "ownpaper-indexador-v1",
            "registros": registros,
            "autores": autores,
        })
        self.stdout.write(f"Registros exportados: {len(registros)}.")
