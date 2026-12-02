from django.core.management.base import BaseCommand

from editorial.publicacao import publicar_agendadas


class Command(BaseCommand):
    help = "Publica as versões agendadas cujo horário já chegou."

    def handle(self, *args, **options):
        total = publicar_agendadas()
        self.stdout.write(f"Publicações processadas: {total}")
