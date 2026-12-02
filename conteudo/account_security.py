import secrets
import string
from copy import copy
from datetime import timedelta

from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.views import INTERNAL_RESET_SESSION_TOKEN, PasswordResetConfirmView
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import redirect
from django.urls import reverse, reverse_lazy
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django_otp import devices_for_user
from django_otp.plugins.otp_static.models import StaticDevice, StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice
from wagtail.admin.forms.auth import PasswordChangeForm

from .access import is_author, is_reviewer
from .audit import registrar_auditoria
from .models import Autor
from .user_roles import validar_username_painel, vincular_autor_para_usuario


def _aguardando_primeiro_acesso(usuario):
    return usuario and usuario.is_staff and not usuario.is_active and not usuario.has_usable_password()


class PrimeiroAcessoTokenGenerator:
    salt = "ownpaper.primeiro-acesso"
    validade = timedelta(days=3)

    def _assinatura_conta(self, user):
        estado = f"{user.pk}:{user.password}:{user.username}:{user.email}:{user.is_superuser}"
        return salted_hmac(self.salt, estado, algorithm="sha256").hexdigest()

    def make_token(self, user):
        return signing.TimestampSigner(salt=self.salt).sign(self._assinatura_conta(user))

    def check_token(self, user, token):
        if not _aguardando_primeiro_acesso(user) or not token:
            return False
        try:
            assinatura = signing.TimestampSigner(salt=self.salt).unsign(token, max_age=self.validade)
        except signing.BadSignature:
            return False
        return constant_time_compare(assinatura, self._assinatura_conta(user))


_primeiro_acesso_tokens = PrimeiroAcessoTokenGenerator()


def gerar_url_primeiro_acesso(usuario):
    if not _aguardando_primeiro_acesso(usuario):
        raise ValueError("A conta precisa estar inativa e sem senha para emitir o link.")
    caminho = reverse(
        "primeiro_acesso",
        kwargs={
            "uidb64": urlsafe_base64_encode(force_bytes(usuario.pk)),
            "token": _primeiro_acesso_tokens.make_token(usuario),
        },
    )
    return f"{settings.PUBLIC_BASE_URL.rstrip('/')}{caminho}"


class PrimeiroAcessoForm(SetPasswordForm):
    nome = forms.CharField(label="Nome completo", max_length=150)
    username = forms.CharField(label="Nome de usuário", max_length=150)
    identificacao_publica = forms.ChoiceField(
        label="Exibir nas matérias e no perfil de autor",
        choices=Autor.IdentificacaoPublica.choices,
        initial=Autor.IdentificacaoPublica.NOME,
    )
    field_order = ["nome", "username", "identificacao_publica", "new_password1", "new_password2"]

    def __init__(self, user, *args, **kwargs):
        super().__init__(user, *args, **kwargs)
        if user is not None:
            self.initial.setdefault("nome", user.get_full_name())
            self.initial.setdefault("username", user.username)

    def clean_username(self):
        return validar_username_painel(self.cleaned_data["username"], self.user)

    def clean(self):
        self.user = copy(self.user)
        self.user.first_name = self.cleaned_data.get("nome", self.user.first_name)
        self.user.username = self.cleaned_data.get("username", self.user.username)
        return super().clean()


class PrimeiroAcessoView(PasswordResetConfirmView):
    template_name = "registration/primeiro_acesso.html"
    form_class = PrimeiroAcessoForm
    token_generator = _primeiro_acesso_tokens
    success_url = reverse_lazy("two_factor:login")

    def form_valid(self, form):
        username = form.cleaned_data["username"]
        try:
            with transaction.atomic():
                usuario = get_user_model().objects.select_for_update().get(pk=self.user.pk)
                token = self.request.session.get(INTERNAL_RESET_SESSION_TOKEN)
                if not self.token_generator.check_token(usuario, token):
                    self.validlink = False
                    return self.form_invalid(form)

                usuario.username = validar_username_painel(username, usuario)
                usuario.first_name = form.cleaned_data["nome"]
                usuario.last_name = ""
                usuario.is_active = True
                form.user = usuario
                form.save()

                if is_author(usuario) or is_reviewer(usuario):
                    autor = getattr(usuario, "autor_vinculado", None)
                    if autor is None:
                        autor = vincular_autor_para_usuario(
                            usuario, username_sugerido=f"autor-{usuario.pk}", nome=usuario.first_name,
                        )
                    autor.identificacao_publica = form.cleaned_data["identificacao_publica"]
                    autor.save(update_fields=["identificacao_publica"])

                registrar_auditoria(request=self.request, usuario=usuario, acao="usuario_primeiro_acesso", alvo=usuario)
        except IntegrityError:
            try:
                validar_username_painel(username, self.user)
            except ValidationError as erro:
                form.add_error("username", erro)
                return self.form_invalid(form)
            raise
        except ValidationError as erro:
            form.add_error(None, erro.messages)
            return self.form_invalid(form)

        self.request.session.pop(INTERNAL_RESET_SESSION_TOKEN, None)
        return redirect(self.get_success_url())


def validar_token_2fa_conta(user, token):
    codigo = (token or "").strip().replace(" ", "")
    if not codigo:
        return False, "Informe o código do autenticador para trocar a senha."

    dispositivos = list(devices_for_user(user, confirmed=True))
    if not dispositivos:
        return (
            False,
            "Você precisa configurar o autenticador em duas etapas para trocar a senha.",
        )

    for dispositivo in dispositivos:
        if dispositivo.verify_token(codigo):
            return True, ""

    return False, "Código do autenticador inválido."


def gerar_codigos_recuperacao(user, quantidade=10):
    dispositivo, _ = StaticDevice.objects.get_or_create(
        user=user,
        name="backup-codes",
        defaults={"confirmed": True},
    )
    if not dispositivo.confirmed:
        dispositivo.confirmed = True
        dispositivo.save(update_fields=["confirmed"])

    dispositivo.token_set.all().delete()

    codigos = []
    for _ in range(max(1, int(quantidade))):
        codigo = "".join(secrets.choice(string.digits) for _ in range(10))
        StaticToken.objects.create(device=dispositivo, token=codigo)
        codigos.append(codigo)
    return codigos


def usuario_tem_totp(user):
    return TOTPDevice.objects.filter(user=user, confirmed=True).exists()


def total_backup_codes(user):
    backup_device = StaticDevice.objects.filter(user=user, confirmed=True).first()
    return backup_device.token_set.count() if backup_device else 0


class OwnPaperPasswordChangeForm(PasswordChangeForm):
    token_2fa = forms.CharField(
        label="Código do autenticador (2FA)",
        required=False,
        help_text="Obrigatório para alterar a senha no painel.",
        widget=forms.TextInput(
            attrs={
                "inputmode": "numeric",
                "autocomplete": "one-time-code",
            }
        ),
    )

    def clean(self):
        cleaned_data = super().clean()
        if self.errors:
            return cleaned_data

        token_valido, mensagem = validar_token_2fa_conta(
            self.user,
            cleaned_data.get("token_2fa"),
        )
        if not token_valido:
            self.add_error("token_2fa", mensagem)
        return cleaned_data


    def save(self, commit=True):
        user = super().save(commit=commit)
        from conteudo.audit import registrar_auditoria

        registrar_auditoria(
            request=None,
            usuario=self.user,
            acao="usuario_trocou_senha",
            alvo=self.user,
            detalhes="Senha alterada na conta nativa com validação de 2FA.",
        )
        return user


class BackupCodesAccountForm(forms.Form):
    senha_atual = forms.CharField(
        label="Senha atual",
        widget=forms.PasswordInput,
        required=True,
    )
    token_2fa = forms.CharField(
        label="Código atual do autenticador (2FA)",
        widget=forms.TextInput(
            attrs={
                "inputmode": "numeric",
                "autocomplete": "one-time-code",
            }
        ),
        required=True,
    )

    def __init__(self, user, request=None, *args, **kwargs):
        self.user = user
        self.request = request
        super().__init__(*args, **kwargs)

    def clean_senha_atual(self):
        senha = self.cleaned_data["senha_atual"]
        if not self.user.check_password(senha):
            raise forms.ValidationError("A senha atual informada está incorreta.")
        return senha

    def clean(self):
        cleaned_data = super().clean()
        if self.errors:
            return cleaned_data

        if not usuario_tem_totp(self.user):
            self.add_error(
                "token_2fa",
                "Configure o autenticador principal (TOTP) antes de gerar backup codes.",
            )
            return cleaned_data

        token_valido, mensagem = validar_token_2fa_conta(
            self.user,
            cleaned_data.get("token_2fa"),
        )
        if not token_valido:
            self.add_error("token_2fa", mensagem)
        return cleaned_data

    def save(self):
        codigos = gerar_codigos_recuperacao(self.user, quantidade=10)
        if self.request is not None:
            self.request.session["backup_codes_gerados"] = codigos
            from conteudo.audit import registrar_auditoria

            registrar_auditoria(
                request=self.request,
                acao="usuario_regenerou_backup_codes_2fa",
                alvo=self.user,
                detalhes="Regenerou 10 códigos de recuperação do 2FA na conta nativa.",
            )
        return codigos
