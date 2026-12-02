from django.core.management.base import BaseCommand

from editorial.backups import agendar, limpar_antigos, processar


class Command(BaseCommand):
    help = "Processa backups solicitados e a agenda diária, quando habilitada."

    def handle(self, *args, **options):
        agendar()
        processar()
        limpar_antigos()
        self.stdout.write("Fila de backups processada.")
