import secrets
from datetime import timedelta
from urllib.parse import urlencode

from django import forms
from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.http import Http404
from django.middleware.csrf import rotate_token
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .limites import consumir
from . import oauth_leitor, turnstile
from .models import AcessoLeitor, EmailFila, IdentidadeLeitor, Leitor
from .rede import ip_da_requisicao
from .siteconfig import nome_site

SESSAO_LEITOR = "ownpaper_leitor"
SESSAO_CODIGO = "ownpaper_leitor_codigo"
SESSAO_OAUTH = "ownpaper_leitor_oauth"
SESSAO_VINCULO = "ownpaper_leitor_vinculo"
SESSAO_CADASTRO = "ownpaper_leitor_cadastro"
VIGENCIA_SESSAO = timedelta(days=30)


class SolicitarAcessoForm(forms.Form):
    email = forms.EmailField(label="E-mail", max_length=254)
    consentimento = forms.BooleanField(label="Autorizo o uso do e-mail para confirmar meu acesso.")


class CadastroLeitorForm(forms.Form):
    nome = forms.CharField(label="Nome para exibição", max_length=150, widget=forms.TextInput(attrs={"autocomplete": "nickname"}))

    def clean_nome(self):
        return " ".join(self.cleaned_data["nome"].split())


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
    acesso = AcessoLeitor(email=email, expira_em=agora + timedelta(minutes=15))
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
    acesso.usado_em = agora
    acesso.save(update_fields=["usado_em", "tentativas"])
    return acesso


@transaction.atomic
def _identificar(email, nome, *, vinculo=None):
    leitor, _ = Leitor.objects.get_or_create(
        email__iexact=email, defaults={"email": email, "nome": nome or "Leitor", "email_verificado_em": timezone.now()},
    )
    if not leitor.ativo:
        return None
    if vinculo:
        identidade, _ = IdentidadeLeitor.objects.get_or_create(
            provedor=vinculo["provedor"], sujeito=vinculo["sujeito"], defaults={"leitor": leitor},
        )
        if identidade.leitor_id != leitor.pk:
            return None
    return leitor


def _logar(request, leitor, destino):
    request.session.cycle_key()
    for chave in (SESSAO_CODIGO, SESSAO_OAUTH, SESSAO_VINCULO, SESSAO_CADASTRO):
        request.session.pop(chave, None)
    request.session[SESSAO_LEITOR] = {
        "pk": leitor.pk, "fim": int((timezone.now() + VIGENCIA_SESSAO).timestamp()),
    }
    rotate_token(request)
    messages.success(request, "Acesso confirmado.")
    return redirect(destino)


_ROTAS_ACESSO = {"entrada": "entrar_leitor", "codigo": "codigo_leitor", "cadastro": "cadastro_leitor"}


def _redirecionar_etapa(request, etapa, destino):
    query = {"next": destino}
    if request.GET.get("modal") == "1":
        query["modal"] = "1"
    caminho = reverse(f"editorial:{_ROTAS_ACESSO[etapa]}")
    return redirect(f"{caminho}?{urlencode(query)}")


def _pagina_acesso(request, form, destino, *, etapa="entrada"):
    modal = request.GET.get("modal") == "1"
    caminho = reverse(f"editorial:{_ROTAS_ACESSO[etapa]}")
    return render(request, "editorial/leitor_form.html" if modal else "editorial/leitor_acesso.html", {
        "form": form, "next": destino, "etapa": etapa,
        "vinculo_provedor": oauth_leitor.provedores_habilitados().get(request.session.get(SESSAO_VINCULO, {}).get("provedor")),
        "acao_leitor": caminho + ("?modal=1" if modal else ""),
    })


@never_cache
@require_http_methods(["GET", "POST"])
def entrar(request):
    destino = _destino(request)
    vinculo = request.session.get(SESSAO_VINCULO, {})
    if vinculo and vinculo["fim"] < int(timezone.now().timestamp()):
        request.session.pop(SESSAO_VINCULO, None)
        vinculo = {}
    form = SolicitarAcessoForm(request.POST or None)
    if request.method == "POST" and form.is_valid() and turnstile.verificar(form, request, "entrar_leitor"):
        acesso = _criar_codigo(request, form)
        if acesso is not None:
            request.session.pop(SESSAO_CADASTRO, None)
            request.session[SESSAO_CODIGO] = str(acesso.pk)
            if vinculo:
                request.session[SESSAO_VINCULO] = {**vinculo, "codigo": str(acesso.pk), "fim": int(acesso.expira_em.timestamp())}
            return _redirecionar_etapa(request, "codigo", destino)
        form.add_error(None, "Aguarde alguns minutos para solicitar outro código.")
    return _pagina_acesso(request, form, destino)


@never_cache
@require_http_methods(["GET", "POST"])
def confirmar(request):
    destino = _destino(request)
    pk = request.session.get(SESSAO_CODIGO)
    if not pk:
        return _redirecionar_etapa(request, "entrada", destino)
    form = CodigoForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        vinculo = request.session.get(SESSAO_VINCULO, {})
        if vinculo.get("codigo") != pk or vinculo.get("fim", 0) < int(timezone.now().timestamp()):
            vinculo = None
        acesso = _validar_codigo(pk, form.cleaned_data["codigo"])
        if acesso is None:
            form.add_error("codigo", "Código incorreto, expirado ou já utilizado.")
        elif Leitor.objects.filter(email__iexact=acesso.email).exists():
            leitor = _identificar(acesso.email, "", vinculo=vinculo)
            if leitor:
                return _logar(request, leitor, destino)
            form.add_error(None, "Não foi possível acessar esta conta.")
        else:
            request.session.cycle_key()
            request.session.pop(SESSAO_CODIGO, None)
            request.session.pop(SESSAO_VINCULO, None)
            request.session[SESSAO_CADASTRO] = {
                "email": acesso.email, "nome": (vinculo or {}).get("nome") or acesso.nome_sugerido,
                "vinculo": vinculo, "destino": destino, "fim": int((timezone.now() + timedelta(minutes=15)).timestamp()),
            }
            return _redirecionar_etapa(request, "cadastro", destino)
    return _pagina_acesso(request, form, destino, etapa="codigo")


@never_cache
@require_http_methods(["GET", "POST"])
def cadastrar(request):
    cadastro = request.session.get(SESSAO_CADASTRO, {})
    destino = cadastro.get("destino") or _destino(request)
    if cadastro.get("fim", 0) < int(timezone.now().timestamp()):
        request.session.pop(SESSAO_CADASTRO, None)
        return _redirecionar_etapa(request, "entrada", destino)
    form = CadastroLeitorForm(request.POST if request.method == "POST" else None, initial={"nome": cadastro.get("nome", "")})
    if request.method == "POST" and form.is_valid():
        leitor = _identificar(cadastro["email"], form.cleaned_data["nome"], vinculo=cadastro.get("vinculo"))
        if leitor:
            return _logar(request, leitor, destino)
        request.session.pop(SESSAO_CADASTRO, None)
        messages.error(request, "Não foi possível concluir este acesso. Solicite um novo código.")
        return _redirecionar_etapa(request, "entrada", destino)
    return _pagina_acesso(request, form, destino, etapa="cadastro")


@require_POST
def sair(request):
    for chave in (SESSAO_LEITOR, SESSAO_CODIGO, SESSAO_OAUTH, SESSAO_VINCULO, SESSAO_CADASTRO):
        request.session.pop(chave, None)
    request.session.cycle_key()
    rotate_token(request)
    return redirect(_destino(request))


def _retorno_oauth(provedor):
    return settings.PUBLIC_BASE_URL + reverse("editorial:oauth_leitor_retorno", args=[provedor])


@never_cache
@require_POST
def oauth_iniciar(request, provedor):
    if provedor not in oauth_leitor.provedores_habilitados():
        raise Http404
    estado, verificador = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    request.session.pop(SESSAO_VINCULO, None)
    request.session.pop(SESSAO_CODIGO, None)
    request.session.pop(SESSAO_CADASTRO, None)
    request.session[SESSAO_OAUTH] = {
        "provedor": provedor, "estado": estado, "verificador": verificador, "destino": _destino(request),
        "fim": int((timezone.now() + timedelta(minutes=10)).timestamp()),
    }
    return redirect(oauth_leitor.autorizar(provedor, _retorno_oauth(provedor), estado, verificador))


@never_cache
@require_GET
def oauth_retorno(request, provedor):
    if provedor not in oauth_leitor.provedores_habilitados():
        raise Http404
    fluxo = request.session.get(SESSAO_OAUTH, {})
    estado = request.GET.get("state", "")
    codigo = request.GET.get("code", "")
    if not (fluxo.get("provedor") == provedor and fluxo.get("fim", 0) >= int(timezone.now().timestamp())
            and len(estado) <= 128 and constant_time_compare(fluxo["estado"], estado)):
        messages.error(request, "Este pedido de acesso expirou. Inicie o acesso de novo.")
        return exigencia(request, destino=reverse("editorial:home"))
    request.session.pop(SESSAO_OAUTH, None)
    destino = fluxo["destino"]
    try:
        if not 0 < len(codigo) <= 2048:
            raise ValueError("Código inválido")
        perfil = oauth_leitor.perfil(provedor, codigo, _retorno_oauth(provedor), fluxo["verificador"])
    except (OSError, ValueError):
        messages.error(request, "Não foi possível confirmar o acesso pelo provedor. Tente novamente.")
        return exigencia(request, destino=destino)
    vinculo = {"provedor": provedor, "sujeito": perfil["sujeito"]}
    identidade = IdentidadeLeitor.objects.filter(**vinculo).select_related("leitor").first()
    if identidade:
        if identidade.leitor.ativo:
            return _logar(request, identidade.leitor, destino)
    elif perfil["email"]:
        leitor = _identificar(perfil["email"], perfil["nome"], vinculo=vinculo)
        if leitor:
            return _logar(request, leitor, destino)
    else:
        request.session[SESSAO_VINCULO] = {
            **vinculo, "nome": perfil["nome"], "fim": int((timezone.now() + timedelta(minutes=15)).timestamp()),
        }
        return exigencia(request, destino=destino)
    messages.error(request, "Não foi possível acessar esta conta.")
    return exigencia(request, destino=destino)
