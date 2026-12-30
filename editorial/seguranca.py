from django.contrib.auth import get_user_model
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import path
from django_otp.plugins.otp_totp.models import TOTPDevice
from two_factor.urls import urlpatterns as rotas_biblioteca
from two_factor.views import LoginView, QRGeneratorView, SetupCompleteView, SetupView

from .auditoria import registrar
from .limites import JANELA_SEGUNDOS, consumir
from .rede import ip_da_requisicao
from .recuperacao import EXIBIR_CODIGO, emitir_codigo, preparar_codigo, trocar
from .siteconfig import nome_site


class LoginPainelView(LoginView):
    def get_prefix(self, request, *args, **kwargs):
        return "login_view"

    def post(self, request, *args, **kwargs):
        if not consumir("login-painel", ip_da_requisicao(request), limite_ip=20):
            return HttpResponse(
                "Limite de tentativas de acesso atingido. Tente em alguns minutos.",
                status=429,
                headers={"Retry-After": str(JANELA_SEGUNDOS)},
            )
        return super().post(request, *args, **kwargs)


class QRCodeView(QRGeneratorView):
    def get_issuer(self):
        return nome_site()


class ConfigurarAutenticadorView(SetupView):
    def get_prefix(self, request, *args, **kwargs):
        return "setup_view"

    @transaction.atomic
    def done(self, form_list, **kwargs):
        user = get_user_model().objects.select_for_update().get(pk=self.request.user.pk)
        if TOTPDevice.objects.filter(user=user, confirmed=True).exists():
            return redirect("editorial:conta")
        resposta = super().done(form_list, **kwargs)
        self.request.session[EXIBIR_CODIGO] = emitir_codigo(user)
        registrar("usuario_configurou_autenticador", usuario=user, alvo=user, request=self.request)
        return resposta


class AutenticadorConfiguradoView(SetupCompleteView):
    def get(self, request, *args, **kwargs):
        if request.session.get(EXIBIR_CODIGO):
            return self.render_to_response(self.get_context_data())
        return super().get(request, *args, **kwargs)

    def get_context_data(self):
        return {**super().get_context_data(), "codigo": self.request.session.pop(EXIBIR_CODIGO, None)}


# Keep the public URL names used by the library for setup and recovery.
rotas_two_factor = (
    [
        path("account/login/", LoginPainelView.as_view(), name="login"),
        path("account/two_factor/setup/", ConfigurarAutenticadorView.as_view(), name="setup"),
        path("account/two_factor/setup/complete/", AutenticadorConfiguradoView.as_view(), name="setup_complete"),
        path("account/two_factor/qrcode/", QRCodeView.as_view(), name="qr"),
        path("account/two_factor/backup/tokens/", preparar_codigo, name="backup_tokens"),
        path("account/two_factor/trocar/", trocar, name="trocar_autenticador"),
        *[
            rota for rota in rotas_biblioteca[0]
            if rota.name not in {"login", "setup", "setup_complete", "qr", "backup_tokens", "disable"}
        ],
    ],
    rotas_biblioteca[1],
)
