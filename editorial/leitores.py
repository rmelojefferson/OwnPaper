import secrets
from datetime import timedelta
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.db import transaction
from django.middleware.csrf import rotate_token
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from .limites import consumir
from .models import AcessoLeitor, EmailFila, Leitor
from .rede import ip_da_requisicao

SESSAO_LEITOR = "ownpaper_leitor"
SESSAO_CODIGO = "ownpaper_leitor_codigo"
VIGENCIA_SESSAO = timedelta(days=30)
from .siteconfig import nome_site


class SolicitarAcessoForm(forms.Form):
    email = forms.EmailField(label="E-mail")
    nome = forms.CharField(
        label="Nome para exibição", max_length=150, required=False,
        help_text="Informe no primeiro acesso. O nome aparece nos comentários que você publicar.",
    )
    consentimento = forms.BooleanField(label="Autorizo o uso do e-mail para confirmar meu acesso.")


class CodigoForm(forms.Form):
    codigo = forms.RegexField(
        label="Código de 6 dígitos", regex=r"^[0-9]{6}$", max_length=6,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "one-time-code"}),
    )


def _destino(request):
    url = request.POST.get("next") or request.GET.get("next") or reverse("editorial:home")
    if not url.startswith("/") or not url_has_allowed_host_and_scheme(
        url, allowed_hosts={request.get_host()}, require_https=request.is_secure(),
    ):
        return reverse("editorial:home")
    return url


def exigencia(request, *, destino=None):
    query = urlencode({"next": destino or request.path})
    return redirect(f"{reverse('editorial:entrar_leitor')}?{query}")


def leitor_atual(request):
    dados = request.session.get(SESSAO_LEITOR, {})
    if dados.get("fim", 0) < int(timezone.now().timestamp()):
        return None
    return Leitor.objects.filter(pk=dados.get("pk"), ativo=True).first()


def _hash(codigo_pk, codigo):
    return salted_hmac("ownpaper.leitores.codigo", f"{codigo_pk}:{codigo}", algorithm="sha256").hexdigest()


@transaction.atomic
def _criar_codigo(request, form):
    dados = form.cleaned_data
    email = dados["email"].casefold()
    if not consumir("acesso-publico", ip_da_requisicao(request), email):
        return None
    agora = timezone.now()
    codigo = f"{secrets.randbelow(1_000_000):06d}"
    acesso = AcessoLeitor(email=email, nome_sugerido=dados["nome"], expira_em=agora + timedelta(minutes=15))
    acesso.codigo_hash = _hash(acesso.pk, codigo)
    acesso.save()
    EmailFila.objects.create(
        destinatario=email, assunto=f"Código de acesso a {nome_site()}",
        texto=f"Seu código de acesso é {codigo}. Ele expira em 15 minutos.",
    )
    return acesso


@transaction.atomic
def _validar_codigo(pk, codigo):
    agora = timezone.now()
    acesso = AcessoLeitor.objects.select_for_update().filter(
        pk=pk, expira_em__gt=agora, tentativas__lt=5, usado_em__isnull=True,
    ).first()
    if not acesso:
        return None
    acesso.tentativas += 1
    if not constant_time_compare(_hash(acesso.pk, codigo), acesso.codigo_hash):
        acesso.save(update_fields=["tentativas"])
        return None
    leitor, _ = Leitor.objects.get_or_create(
        email=acesso.email,
        defaults={"nome": acesso.nome_sugerido or "Leitor", "email_verificado_em": agora},
    )
    acesso.usado_em = agora
    acesso.save(update_fields=["usado_em", "tentativas"])
    return leitor


@never_cache
@require_http_methods(["GET", "POST"])
def entrar(request):
    destino = _destino(request)
    form = SolicitarAcessoForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        acesso = _criar_codigo(request, form)
        if acesso is not None:
            request.session[SESSAO_CODIGO] = str(acesso.pk)
            return redirect(f"{reverse('editorial:codigo_leitor')}?{urlencode({'next': destino})}")
        form.add_error(None, "Aguarde alguns minutos para solicitar outro código.")
    return render(request, "editorial/leitor_acesso.html", {"form": form, "next": destino, "confirmando": False})


@never_cache
@require_http_methods(["GET", "POST"])
def confirmar(request):
    destino = _destino(request)
    pk = request.session.get(SESSAO_CODIGO)
    if not pk:
        return redirect("editorial:entrar_leitor")
    form = CodigoForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        leitor = _validar_codigo(pk, form.cleaned_data["codigo"])
        if leitor:
            request.session.cycle_key()
            request.session.pop(SESSAO_CODIGO, None)
            request.session[SESSAO_LEITOR] = {
                "pk": leitor.pk, "fim": int((timezone.now() + VIGENCIA_SESSAO).timestamp()),
            }
            rotate_token(request)
            messages.success(request, "Acesso confirmado.")
            return redirect(destino)
        form.add_error("codigo", "Código incorreto, expirado ou já utilizado.")
    return render(request, "editorial/leitor_acesso.html", {"form": form, "next": destino, "confirmando": True})


@require_POST
def sair(request):
    request.session.pop(SESSAO_LEITOR, None)
    request.session.pop(SESSAO_CODIGO, None)
    return redirect(_destino(request))
