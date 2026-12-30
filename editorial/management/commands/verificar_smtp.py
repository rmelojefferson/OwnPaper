from django.conf import settings
from django.core.mail import get_connection
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Verifica a conexão, a criptografia e a autenticação SMTP sem enviar mensagens."

    def handle(self, *args, **options):
        if settings.EMAIL_BACKEND != "django.core.mail.backends.smtp.EmailBackend":
            raise CommandError("O transporte configurado não é SMTP.")
        if not (settings.EMAIL_USE_SSL or settings.EMAIL_USE_TLS):
            raise CommandError("Configure SSL ou STARTTLS antes de testar o SMTP.")
        if not (settings.EMAIL_HOST_USER and settings.EMAIL_HOST_PASSWORD):
            raise CommandError("O usuário e a senha do SMTP precisam estar configurados.")
        transporte = get_connection()
        try:
            transporte.open()
            transporte.close()
        except (OSError, ValueError) as exc:
            raise CommandError(f"Falha de conexão ou autenticação SMTP ({type(exc).__name__}).") from None
        self.stdout.write(self.style.SUCCESS("Conexão SMTP autenticada com criptografia."))
