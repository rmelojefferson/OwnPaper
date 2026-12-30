from time import sleep

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from editorial.seo import processar_sugestao


class Command(BaseCommand):
    help = "Processa a fila de sugestões de SEO."

    def add_arguments(self, parser):
        parser.add_argument("--continuo", action="store_true")

    def handle(self, *args, **options):
        while True:
            close_old_connections()
            processada = processar_sugestao()
            if not options["continuo"]:
                return
            if not processada:
                sleep(2)
