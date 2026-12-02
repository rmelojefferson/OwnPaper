import secrets
import string

from django.contrib.auth import get_user_model
from django.db import transaction
from django.shortcuts import redirect
from django.urls import path
from django_otp.plugins.otp_static.models import StaticDevice, StaticToken
from two_factor.urls import urlpatterns as rotas_biblioteca
from two_factor.views import BackupTokensView, QRGeneratorView

from .auditoria import registrar
from .siteconfig import nome_site


class QRCodeView(QRGeneratorView):
    def get_issuer(self):
        return nome_site()


class CodigosRecuperacaoView(BackupTokensView):
    def get_context_data(self, **kwargs):
        return {
            "form": self.get_form(),
            "codigos": StaticToken.objects.filter(
                device__user=self.request.user, device__confirmed=True,
            ).order_by("pk"),
        }

    @transaction.atomic
    def form_valid(self, form):
        user = get_user_model().objects.select_for_update().get(pk=self.request.user.pk)
        StaticToken.objects.filter(device__user=user).delete()
        dispositivo = StaticDevice.objects.filter(user=user, confirmed=True).order_by("pk").first()
        if dispositivo is None:
            dispositivo = StaticDevice.objects.create(user=user, name="backup-codes", confirmed=True)
        codigos = set()
        while len(codigos) < self.number_of_tokens:
            codigos.add("".join(secrets.choice(string.digits) for _ in range(10)))
        StaticToken.objects.bulk_create(
            StaticToken(device=dispositivo, token=codigo) for codigo in sorted(codigos)
        )
        registrar("usuario_gerou_codigos_recuperacao", usuario=user, alvo=user, request=self.request)
        return redirect(self.success_url)


# Keep the public URL names used by the library for setup and recovery.
rotas_two_factor = (
    [
        path("account/two_factor/qrcode/", QRCodeView.as_view(), name="qr"),
        path("account/two_factor/backup/tokens/", CodigosRecuperacaoView.as_view(), name="backup_tokens"),
        *[rota for rota in rotas_biblioteca[0] if rota.name not in {"qr", "backup_tokens", "disable"}],
    ],
    rotas_biblioteca[1],
)
