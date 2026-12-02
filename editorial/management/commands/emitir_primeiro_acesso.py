from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from editorial.contas import emitir_primeiro_acesso


class Command(BaseCommand):
    help = "Emite um link de primeiro acesso de 72 horas para uma conta inativa e sem senha."

    def add_arguments(self, parser):
        parser.add_argument("username")

    def handle(self, *args, **options):
        try:
            self.stdout.write(emitir_primeiro_acesso(options["username"]))
        except (get_user_model().DoesNotExist, ValidationError) as erro:
            raise CommandError(str(erro)) from erro
