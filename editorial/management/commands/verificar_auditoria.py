from django.core.management.base import BaseCommand, CommandError

from editorial.auditoria import verificar


class Command(BaseCommand):
    help = "Verifica a sequência e os hashes dos registros de auditoria."

    def handle(self, *args, **options):
        resultado = verificar()
        sequencia = resultado["sequencia"]
        if not resultado["ok"]:
            raise CommandError(f"Falha na cadeia de auditoria na sequência {sequencia}.")
        self.stdout.write(f"Cadeia íntegra. Registros verificados: {sequencia}.")
