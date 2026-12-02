from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from config.arquivo_migracao import gravar_privado
from conteudo.models import AuditLog


class Command(BaseCommand):
    help = "Exporta a cadeia de auditoria original para uma migração privada."

    def add_arguments(self, parser):
        parser.add_argument("arquivo", type=Path)

    def handle(self, *args, **options):
        with transaction.atomic():
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            if not AuditLog.verificar_integridade()["ok"]:
                raise CommandError("A cadeia de origem apresenta divergências. Investigue antes de migrar.")
            registros = list(AuditLog.objects.order_by("sequencia").values())
        gravar_privado(options["arquivo"], {"formato": "ownpaper-auditoria-v1", "registros": registros})
        self.stdout.write(f"Registros exportados: {len(registros)}.")
