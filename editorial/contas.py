from copy import copy
from datetime import timedelta
from functools import wraps
from urllib.parse import urlencode, urlsplit

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import PasswordResetForm, SetPasswordForm
from django.contrib.auth.views import INTERNAL_RESET_SESSION_TOKEN, PasswordResetConfirmView, PasswordResetView, redirect_to_login
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.signing import BadSignature, TimestampSigner
from django.db import IntegrityError, transaction
from django.db.models import Value
from django.db.models.functions import Lower
from django.shortcuts import redirect, render
from django.template import loader
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.http import url_has_allowed_host_and_scheme, urlsafe_base64_encode
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from django_otp.plugins.otp_totp.models import TOTPDevice

from .auditoria import registrar
from .identidade_conta import sincronizar_leitor
from .limites import consumir
from .models import Autor, EmailFila, Leitor, PerfilPainel
from .orcid import normalizar_orcid
from .permissoes import GRUPO_AUTOR, GRUPO_REVISOR, tem_papel, usuario_painel
from .rede import ip_da_requisicao
from .siteconfig import nome_site


def painel_required(view=None, *, termos=True):
    def decorate(function):
        @wraps(function)
        @never_cache
        def wrapped(request, *args, **kwargs):
            acesso = _verificar_acesso(request, termos=termos)
            if acesso:
                return acesso
            return function(request, *args, **kwargs)

        return wrapped

    return decorate(view) if view is not None else decorate


def _verificar_acesso(request, *, termos):
    user = request.user
    if not user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    if not usuario_painel(user):
        raise PermissionDenied
    if not TOTPDevice.objects.filter(user=user, confirmed=True).exists():
        return redirect("two_factor:setup")
    if not user.is_verified():
        return redirect_to_login(request.get_full_path())
    if termos and settings.OWNPAPER_PANEL_TERMS_REQUIRED:
        perfil = PerfilPainel.objects.filter(usuario=user).first()
        if not perfil or not perfil.aceitou_termos_atuais():
            query = urlencode({"next": request.path})
            return redirect(f"{reverse('editorial:termos')}?{query}")
    return None


class TermosForm(forms.Form):
    aceitou = forms.BooleanField(label="Li e aceito os termos de uso do painel")
    next = forms.CharField(required=False, widget=forms.HiddenInput)


@painel_required(termos=False)
@require_http_methods(["GET", "POST"])
def aceitar_termos(request):
    form = TermosForm(request.POST or None, initial={"next": request.GET.get("next")})
    if request.method == "POST" and form.is_valid():
        destino = form.cleaned_data["next"]
        seguro = url_has_allowed_host_and_scheme(
            destino, {request.get_host()}, require_https=request.is_secure(),
        )
        path = urlsplit(destino).path if seguro else ""
        if not path.startswith("/admin/") or path == reverse("editorial:termos"):
            destino = reverse("editorial:painel")

        with transaction.atomic():
            perfil, _ = PerfilPainel.objects.update_or_create(
                usuario=request.user,
                defaults={
                    "termos_painel_versao": settings.OWNPAPER_PANEL_TERMS_VERSION,
                    "aceitou_termos_painel_em": timezone.now(),
                    "aceitou_termos_painel_ip": ip_da_requisicao(request)[:64],
                    "aceitou_termos_painel_user_agent": request.META.get("HTTP_USER_AGENT", "")[:255],
                },
            )
            registrar("painel_termos_aceitos", usuario=request.user, alvo=perfil, request=request)
        resposta = redirect(destino)
        resposta.status_code = 303
        return resposta
    return render(request, "editorial/termos.html", {"form": form, "versao": settings.OWNPAPER_PANEL_TERMS_VERSION})


def validar_username(username, usuario):
    user_model = get_user_model()
    username = user_model.normalize_username(username.strip())
    user_model._meta.get_field("username").run_validators(username)
    if username.lower() == "admin" and usuario.username.lower() != "admin":
        raise ValidationError("O nome de usuário 'admin' é reservado.")
    ocupado = user_model.objects.exclude(pk=usuario.pk).alias(username_ci=Lower("username"))
    if (
        ocupado.filter(username_ci=Lower(Value(username))).exists()
        or Leitor.objects.filter(usuario__isnull=True, nome_usuario__iexact=username).exists()
    ):
        raise ValidationError("Este nome de usuário já está em uso.")
    return username


class IdentificacaoForm(forms.Form):
    nome = forms.CharField(label="Nome completo", max_length=150)
    username = forms.CharField(label="Nome de usuário", max_length=150)
    identificacao_publica = forms.ChoiceField(
        label="Exibir nas assinaturas e no perfil", choices=Autor.Identificacao.choices,
    )
    orcid = forms.CharField(label="ORCID", required=False, max_length=60, help_text="Informe o número ou o link do seu registro ORCID.")
    exibir_orcid = forms.BooleanField(label="Exibir meu ORCID no perfil público e nas publicações", required=False)

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        autor = getattr(user, "perfil_autor", None)
        self.initial.update(
            nome=user.get_full_name(),
            username=user.username,
            identificacao_publica=autor.identificacao_publica if autor else Autor.Identificacao.NOME,
            orcid=autor.orcid if autor else "",
            exibir_orcid=bool(autor and autor.exibir_orcid),
        )

    def clean_username(self):
        return validar_username(self.cleaned_data["username"], self.user)

    def clean_orcid(self):
        return normalizar_orcid(self.cleaned_data["orcid"])

    def clean(self):
        dados = super().clean()
        if dados.get("exibir_orcid") and "orcid" in dados and not dados["orcid"]:
            self.add_error("orcid", "Informe o ORCID que deseja exibir.")
        return dados

    def aplicar(self, user):
        user.first_name = self.cleaned_data["nome"]
        user.last_name = ""
        user.username = validar_username(self.cleaned_data["username"], user)

    def atualizar_autor(self, user):
        autor = getattr(user, "perfil_autor", None)
        if autor is None and (tem_papel(user, GRUPO_AUTOR) or tem_papel(user, GRUPO_REVISOR)):
            prefixo = f"autor-{user.pk}"
            slug = prefixo
            contador = 2
            while Autor.objects.filter(slug__iexact=slug).exists():
                slug = f"{prefixo}-{contador}"
                contador += 1
            autor = Autor(usuario=user, slug=slug)
        if autor is not None:
            autor.nome_completo = user.get_full_name()
            autor.identificacao_publica = self.cleaned_data["identificacao_publica"]
            autor.orcid = self.cleaned_data["orcid"]
            autor.exibir_orcid = self.cleaned_data["exibir_orcid"]
            autor.save()


def _validar_colisao(form, user):
    try:
        validar_username(form.cleaned_data["username"], user)
    except ValidationError as erro:
        form.add_error("username", erro)
        return
    raise


@painel_required
@require_http_methods(["GET", "POST"])
def minha_conta(request):
    form = IdentificacaoForm(request.user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                user = get_user_model().objects.select_for_update().get(pk=request.user.pk)
                form.aplicar(user)
                user.save(update_fields=["username", "first_name", "last_name"])
                sincronizar_leitor(user)
                form.atualizar_autor(user)
                registrar("usuario_atualizou_perfil", usuario=user, alvo=user, request=request)
        except IntegrityError:
            _validar_colisao(form, request.user)
        except ValidationError as erro:
            form.add_error("username", erro)
        else:
            messages.success(request, "Perfil atualizado.")
            return redirect("editorial:conta")
    return render(request, "editorial/conta.html", {"form": form})


def pode_emitir_primeiro_acesso(user):
    return bool(
        user and user.is_staff and not user.has_usable_password()
        and (not user.is_active or getattr(user, "perfil_leitor", None))
    )


class PrimeiroAcessoToken:
    salt = "ownpaper.native.primeiro-acesso"
    validade = timedelta(days=3)

    @staticmethod
    def pendente(user):
        return (
            pode_emitir_primeiro_acesso(user)
            and PerfilPainel.objects.filter(usuario=user, primeiro_acesso_pendente=True).exists()
        )

    def _estado(self, user):
        dados = f"{user.pk}:{user.password}:{user.username}:{user.email}:{user.is_superuser}"
        return salted_hmac(self.salt, dados, algorithm="sha256").hexdigest()

    def make_token(self, user):
        return TimestampSigner(salt=self.salt).sign(self._estado(user))

    def check_token(self, user, token):
        if not token or not self.pendente(user):
            return False
        try:
            estado = TimestampSigner(salt=self.salt).unsign(token, max_age=self.validade)
        except BadSignature:
            return False
        return constant_time_compare(estado, self._estado(user))


primeiro_acesso_token = PrimeiroAcessoToken()


@transaction.atomic
def emitir_primeiro_acesso(username, *, responsavel=None):
    user = get_user_model().objects.select_for_update().get(username=username)
    if not pode_emitir_primeiro_acesso(user):
        raise ValidationError("Esta conta já possui acesso ao painel ou precisa ser habilitada por um administrador.")
    if responsavel is not None and user.is_superuser:
        raise PermissionDenied
    user.set_unusable_password()
    user.save(update_fields=["password"])
    PerfilPainel.objects.update_or_create(usuario=user, defaults={"primeiro_acesso_pendente": True})
    registrar("primeiro_acesso_emitido", usuario=responsavel, alvo=user)
    caminho = reverse(
        "primeiro_acesso", kwargs={
            "uidb64": urlsafe_base64_encode(str(user.pk).encode()),
            "token": primeiro_acesso_token.make_token(user),
        },
    )
    return settings.PUBLIC_BASE_URL + caminho


class PrimeiroAcessoForm(SetPasswordForm, IdentificacaoForm):
    field_order = ["nome", "username", "identificacao_publica", "new_password1", "new_password2"]

    def __init__(self, user, *args, **kwargs):
        super().__init__(user, user, *args, **kwargs)

    def clean(self):
        self.user = copy(self.user)
        self.user.first_name = self.cleaned_data.get("nome", self.user.first_name)
        self.user.username = self.cleaned_data.get("username", self.user.username)
        return super().clean()


class PrimeiroAcessoView(PasswordResetConfirmView):
    template_name = "editorial/primeiro_acesso.html"
    form_class = PrimeiroAcessoForm
    success_url = reverse_lazy("two_factor:login")
    token_generator = primeiro_acesso_token

    def form_valid(self, form):
        try:
            with transaction.atomic():
                user = get_user_model().objects.select_for_update().get(pk=self.user.pk)
                token = self.request.session.get(INTERNAL_RESET_SESSION_TOKEN)
                if not self.token_generator.check_token(user, token):
                    self.validlink = False
                    return self.form_invalid(form)
                form.aplicar(user)
                user.is_active = True
                form.user = user
                form.save()
                sincronizar_leitor(user)
                form.atualizar_autor(user)
                PerfilPainel.objects.filter(usuario=user).update(primeiro_acesso_pendente=False)
                registrar("usuario_primeiro_acesso", usuario=user, alvo=user, request=self.request)
        except IntegrityError:
            _validar_colisao(form, self.user)
            return self.form_invalid(form)
        except ValidationError as erro:
            form.add_error("username", erro)
            return self.form_invalid(form)
        self.request.session.pop(INTERNAL_RESET_SESSION_TOKEN, None)
        return redirect(self.get_success_url())


class RecuperarSenhaForm(PasswordResetForm):
    def send_mail(self, subject_template_name, email_template_name, context, from_email, to_email, **kwargs):
        assunto = "".join(loader.render_to_string(subject_template_name, context).splitlines())
        EmailFila.objects.create(
            destinatario=to_email,
            assunto=assunto,
            texto=loader.render_to_string(email_template_name, context),
            expira_em=timezone.now() + timedelta(seconds=settings.PASSWORD_RESET_TIMEOUT),
        )


class RecuperarSenhaView(PasswordResetView):
    form_class = RecuperarSenhaForm
    template_name = "editorial/password_reset.html"
    email_template_name = "editorial/password_reset_email.txt"
    subject_template_name = "editorial/password_reset_subject.txt"

    def form_valid(self, form):
        if not consumir("recuperar-senha", ip_da_requisicao(self.request), form.cleaned_data["email"]):
            return redirect(self.get_success_url())
        site = urlsplit(settings.PUBLIC_BASE_URL)
        form.save(
            domain_override=site.netloc,
            use_https=site.scheme == "https",
            token_generator=self.token_generator,
            from_email=self.from_email,
            email_template_name=self.email_template_name,
            subject_template_name=self.subject_template_name,
            request=self.request,
            extra_email_context={"site_name": nome_site()},
        )
        return redirect(self.get_success_url())
