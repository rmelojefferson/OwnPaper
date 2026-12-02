from django.core.management.base import BaseCommand

from editorial.dados_pessoais import processar


class Command(BaseCommand):
    help = "Executa pedidos públicos de exclusão confirmados e com prazo vencido."

    def handle(self, *args, **options):
        total = processar()
        self.stdout.write(f"Pedidos concluídos: {total}.")
