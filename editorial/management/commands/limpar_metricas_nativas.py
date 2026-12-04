from django.core.management.base import BaseCommand

from editorial.privacidade import limpar_visitas
from editorial.quiz import limpar_sessoes_visitante


class Command(BaseCommand):
    help = "Aplica a retenção de visitas internas e das sessões de quiz de visitantes."

    def handle(self, *args, **options):
        total = limpar_visitas()
        self.stdout.write(f"Registros expirados removidos: {total}.")
        removidos = limpar_sessoes_visitante()
        self.stdout.write(f"Registros expirados de quizzes de visitantes removidos: {removidos}.")
