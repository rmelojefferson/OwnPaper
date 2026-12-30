import os

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from psycopg import sql


PAPEL_APP = "ownpaper_app"


class Command(BaseCommand):
    help = "Concede acesso de execução ao OwnPaper sem privilégios de administração."

    @transaction.atomic
    def handle(self, *args, **options):
        if connection.vendor != "postgresql":
            raise CommandError("O provisionamento de papéis exige PostgreSQL.")
        senha = os.environ.get("OWNPAPER_NATIVE_DB_APP_PASSWORD")
        if not senha or senha == connection.settings_dict["PASSWORD"]:
            raise CommandError("Defina uma senha exclusiva para o papel de execução.")
        papel = sql.Identifier(PAPEL_APP)
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(2092115636)")
            cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [PAPEL_APP])
            if cursor.fetchone() is None:
                cursor.execute(sql.SQL("CREATE ROLE {}").format(papel))
            verificador = connection.connection.pgconn.encrypt_password(
                senha.encode(), PAPEL_APP.encode(), b"scram-sha-256",
            ).decode()
            cursor.execute(sql.SQL(
                "ALTER ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION "
                "NOBYPASSRLS PASSWORD {}"
            ).format(papel, sql.Literal(verificador)))
            cursor.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                sql.Identifier(connection.settings_dict["NAME"]), papel,
            ))
            cursor.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(papel))
            for objetos, privilegios in (
                (sql.SQL("TABLES"), sql.SQL("SELECT, INSERT, UPDATE, DELETE")),
                (sql.SQL("SEQUENCES"), sql.SQL("USAGE, SELECT")),
            ):
                cursor.execute(sql.SQL("GRANT {} ON ALL {} IN SCHEMA public TO {}").format(
                    privilegios, objetos, papel,
                ))
                cursor.execute(sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT {} ON {} TO {}").format(
                    privilegios, objetos, papel,
                ))
        self.stdout.write(self.style.SUCCESS("Papel de execução provisionado."))
