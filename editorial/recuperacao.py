import base64
import secrets
from io import BytesIO
from urllib.parse import quote, urlencode

import qrcode
from django import forms
from django.contrib.auth import get_user_model, login
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from django_otp import login as otp_login
from django_otp.oath import TOTP
from django_otp.plugins.otp_static.models import StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice

from .auditoria import registrar
from .contas import painel_required
from .limites import consumir
from .models import PerfilPainel
from .permissoes import usuario_painel
from .rede import ip_da_requisicao
from .siteconfig import nome_site

EXIBIR_CODIGO = "ownpaper_codigo_recuperacao"
TROCA = "ownpaper_troca_autenticador"
VALIDADE_SEGUNDOS = 600


class ConfirmarSenhaForm(forms.Form):
    senha = forms.CharField(label="Senha atual", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))


class RecuperarAutenticadorForm(AuthenticationForm):
    codigo = forms.CharField(
        label="Código de recuperação", max_length=48, widget=forms.PasswordInput(attrs={"autocomplete": "off"}),
    )


class ConfirmarAutenticadorForm(forms.Form):
    codigo = forms.RegexField(r"^[0-9]{6}$", label="Código do novo aplicativo", max_length=6, widget=forms.TextInput(
        attrs={"inputmode": "numeric", "autocomplete": "one-time-code"},
    ))


def emitir_codigo(user):
    bruto = secrets.token_hex(12).upper()
    PerfilPainel.objects.update_or_create(usuario=user, defaults={"codigo_recuperacao_hash": make_password(bruto)})
    StaticToken.objects.filter(device__user=user).delete()
    return "-".join(bruto[i:i + 4] for i in range(0, len(bruto), 4))


@painel_required
@require_http_methods(["GET", "POST"])
def preparar_codigo(request):
    perfil = PerfilPainel.objects.filter(usuario=request.user).first()
    tem_codigo = bool(perfil and perfil.codigo_recuperacao_hash)
    form = ConfirmarSenhaForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if not consumir("preparar-codigo", ip_da_requisicao(request), str(request.user.pk)):
            form.add_error(None, "Aguarde alguns minutos para tentar novamente.")
        else:
            with transaction.atomic():
                user = get_user_model().objects.select_for_update().get(pk=request.user.pk)
                if user.check_password(form.cleaned_data["senha"]):
                    codigo = emitir_codigo(user)
                    registrar("usuario_emitiu_codigo_recuperacao", usuario=user, alvo=user, request=request)
                    return render(request, "two_factor/core/backup_tokens.html", {"codigo": codigo})
            form.add_error("senha", "Confira sua senha.")
    return render(request, "two_factor/core/backup_tokens.html", {"form": form, "tem_codigo": tem_codigo})


def _estado(user):
    codigo_hash = getattr(getattr(user, "painel_perfil", None), "codigo_recuperacao_hash", "")
    return salted_hmac("ownpaper.troca-autenticador", f"{user.get_session_auth_hash()}:{codigo_hash}", algorithm="sha256").hexdigest()


def _qr(user, chave):
    segredo = base64.b32encode(bytes.fromhex(chave)).decode().rstrip("=")
    emissor = nome_site()
    parametros = urlencode({"secret": segredo, "issuer": emissor})
    endereco = f"otpauth://totp/{quote(emissor, safe='')}:{quote(user.get_username(), safe='')}?{parametros}"
    arquivo = BytesIO()
    qrcode.make(endereco).save(arquivo, format="PNG")
    return base64.b64encode(arquivo.getvalue()).decode(), segredo


@transaction.atomic
def _concluir(request, desafio, codigo):
    user = get_user_model().objects.select_for_update().filter(pk=desafio["usuario"]).first()
    if not user or not usuario_painel(user) or not constant_time_compare(_estado(user), desafio["estado"]):
        return False
    totp = TOTP(bytes.fromhex(desafio["chave"]))
    if not totp.verify(int(codigo), tolerance=1):
        return False
    TOTPDevice.objects.filter(user=user).delete()
    novo = TOTPDevice.objects.create(
        user=user, name="default", confirmed=True, key=desafio["chave"], drift=totp.drift, last_t=totp.t(),
    )
    codigo_novo = emitir_codigo(user)
    registrar("usuario_trocou_autenticador", usuario=user, alvo=user, request=request)
    login(request, user)
    otp_login(request, novo)
    request.session.pop(TROCA, None)
    request.session[EXIBIR_CODIGO] = codigo_novo
    return True


@never_cache
@require_http_methods(["GET", "POST"])
def trocar(request):
    desafio = request.session.get(TROCA)
    if desafio and desafio["expira"] <= timezone.now().timestamp():
        request.session.pop(TROCA, None)
        desafio = None
    if request.method == "POST" and request.POST.get("acao") == "cancelar":
        request.session.pop(TROCA, None)
        return redirect("two_factor:trocar_autenticador")

    if desafio:
        user = get_user_model().objects.filter(pk=desafio["usuario"]).first()
        if not user or not usuario_painel(user) or not constant_time_compare(_estado(user), desafio["estado"]):
            request.session.pop(TROCA, None)
            return redirect("two_factor:trocar_autenticador")
        form = ConfirmarAutenticadorForm(request.POST or None)
        if request.method == "POST" and form.is_valid():
            if not consumir("ativar-novo-totp", ip_da_requisicao(request), str(user.pk), limite_ip=8, limite_email=6):
                form.add_error(None, "Aguarde alguns minutos para tentar novamente.")
            elif _concluir(request, desafio, form.cleaned_data["codigo"]):
                return redirect("two_factor:setup_complete")
            else:
                form.add_error("codigo", "Confira o código exibido no novo autenticador.")
        qr, chave = _qr(user, desafio["chave"])
        return render(request, "two_factor/core/trocar_autenticador.html", {"form": form, "qr": qr, "chave": chave})

    form = RecuperarAutenticadorForm(request, request.POST or None, initial={
        "username": request.user.get_username() if request.user.is_authenticated else "",
    })
    if request.method == "POST":
        usuario = request.POST.get("username", "")[:150]
        if not consumir("recuperar-totp", ip_da_requisicao(request), usuario, limite_ip=8, limite_email=5):
            return render(request, "two_factor/core/trocar_autenticador.html", {
                "form": RecuperarAutenticadorForm(request, initial={"username": usuario}),
                "aviso": "Aguarde alguns minutos para tentar novamente.",
            }, status=429)
        elif form.is_valid():
            user = form.get_user()
            perfil = getattr(user, "painel_perfil", None)
            codigo = form.cleaned_data["codigo"].replace("-", "").replace(" ", "").upper()
            if usuario_painel(user) and perfil and perfil.codigo_recuperacao_hash and check_password(codigo, perfil.codigo_recuperacao_hash):
                request.session.cycle_key()
                request.session[TROCA] = {
                    "usuario": user.pk, "estado": _estado(user), "chave": secrets.token_hex(20),
                    "expira": int(timezone.now().timestamp()) + VALIDADE_SEGUNDOS,
                }
                return redirect("two_factor:trocar_autenticador")
            form.add_error(None, "Não foi possível validar a senha e o código de recuperação.")
    return render(request, "two_factor/core/trocar_autenticador.html", {"form": form})
