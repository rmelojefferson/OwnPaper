from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand
from django.core.serializers import serialize
from django.db import connection, transaction
from django_otp.plugins.otp_static.models import StaticDevice, StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice

from config.arquivo_migracao import gravar_privado
from conteudo.models import Autor, UsuarioPainelPerfil


class Command(BaseCommand):
    help = "Exporta contas, perfis e autenticadores para um arquivo privado de migração."

    def add_arguments(self, parser):
        parser.add_argument("arquivo", type=Path)

    def handle(self, *args, **options):
        arquivo = options["arquivo"]
        User = get_user_model()
        with transaction.atomic():
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            dados = {
                "formato": "ownpaper-contas-v1",
                "auth": serialize("python", User.objects.order_by("pk"), fields=[
                    "username", "password", "first_name", "last_name", "email", "is_staff",
                    "is_active", "is_superuser", "last_login", "date_joined", "groups",
                ]),
                "papeis": dict(Group.objects.values_list("pk", "name")),
                "otp": serialize("python", TOTPDevice.objects.order_by("pk")),
                "dispositivos_recuperacao": serialize("python", StaticDevice.objects.order_by("pk")),
                "codigos_recuperacao": serialize("python", StaticToken.objects.order_by("pk")),
                "perfis": list(UsuarioPainelPerfil.objects.order_by("pk").values(
                    "id", "usuario_id", "pode_publicar_direto", "email_monitoramento_respostas",
                    "termos_painel_versao", "aceitou_termos_painel_em", "aceitou_termos_painel_ip",
                    "aceitou_termos_painel_user_agent",
                )),
                "autores": list(Autor.objects.order_by("pk").values(
                    "id", "usuario_admin_id", "username", "nome_completo", "nome_exibicao",
                    "identificacao_publica", "mini_bio", "orcid", "email", "instagram",
                    "mastodon", "lattes_url",
                )),
            }
        gravar_privado(arquivo, dados)
        self.stdout.write(f"Contas exportadas: {len(dados['auth'])}.")
