from django.core.management.base import BaseCommand

from editorial.privacidade import limpar_visitas


class Command(BaseCommand):
    help = "Aplica a retenção dos registros de visitas internas."

    def handle(self, *args, **options):
        total = limpar_visitas()
        self.stdout.write(f"Registros expirados removidos: {total}.")
