from django.core.management.base import BaseCommand

from editorial.envios import processar_fila
from editorial.limites import limpar_expirados


class Command(BaseCommand):
    help = "Envia os e-mails pendentes e registra o resultado no histórico."

    def add_arguments(self, parser):
        parser.add_argument("--limite", type=int, default=100)

    def handle(self, *args, **options):
        limpar_expirados()
        total = processar_fila(max(0, options["limite"]))
        self.stdout.write(f"E-mails processados: {total}.")
