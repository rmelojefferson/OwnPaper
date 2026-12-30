import logging
from datetime import timedelta
from uuid import uuid4

from django import forms
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, transaction
from django.db.models import Count
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from .contas import painel_required
from .html import sanitizar_html
from .models import PaginaInstitucional, VisitaPublica

logger = logging.getLogger(__name__)
COOKIE = "ownpaper_consentimento_v1"
CONSENTIMENTO_DIAS = 180
SESSAO_VISITA = "ownpaper_visita"
OPCOES = {"essencial", "todos"}
PAGINAS = {
    "home", "publicacoes", "institucional", "autor", "categoria", "tag",
    "indexador", "indexador_registro", "quiz_estudo", "contato", "newsletter",
}


class PeriodoForm(forms.Form):
    dias = forms.TypedChoiceField(
        label="Período", choices=[(7, "7 dias"), (30, "30 dias"), (90, "90 dias")], coerce=int, required=False,
    )


def consentimento(request):
    escolha = request.COOKIES.get(COOKIE)
    return escolha if escolha in OPCOES else ""


def _url_gerenciar():
    return reverse("editorial:privacidade_publica") + "?gerenciar=1#gerenciar-cookies"


@never_cache
@require_http_methods(["GET", "POST"])
def preferencias(request):
    if request.method == "POST":
        escolha = request.POST.get("escolha")
        if escolha in OPCOES:
            destino = request.POST.get("next", "")
            if not destino.startswith("/") or not url_has_allowed_host_and_scheme(destino, allowed_hosts=set()):
                destino = reverse("editorial:privacidade_publica") + "#politica-cookies"
            resposta = redirect(destino)
            resposta.status_code = 303
            resposta.set_cookie(
                COOKIE, escolha, max_age=CONSENTIMENTO_DIAS * 24 * 60 * 60, httponly=True,
                secure=settings.SESSION_COOKIE_SECURE, samesite="Lax",
            )
            if escolha == "essencial":
                request.session.pop(SESSAO_VISITA, None)
            return resposta
    return redirect(_url_gerenciar())


@never_cache
@require_safe
def cookies(request):
    if request.GET.get("gerenciar") == "1":
        return redirect(_url_gerenciar())
    return redirect(reverse("editorial:privacidade_publica") + "#politica-cookies")


@require_safe
def termos_publicos(request):
    return redirect(reverse("editorial:privacidade_publica") + "#termos-de-uso")


@never_cache
@require_safe
def publica(request):
    complementos = {
        caminho: [sanitizar_html(conteudo) for conteudo in (resumo, corpo) if conteudo]
        for caminho, resumo, corpo in PaginaInstitucional.objects.filter(
            caminho__in=("privacidade", "termos-de-uso", "termos"), versao_publica__isnull=False,
        ).values_list("caminho", "versao_publica__resumo", "versao_publica__corpo")
    }
    return render(request, "editorial/privacidade.html", {
        "cookie_consentimento": COOKIE,
        "abrir_gerenciamento": request.GET.get("gerenciar") == "1",
        "cookie_sessao": settings.SESSION_COOKIE_NAME, "cookie_csrf": settings.CSRF_COOKIE_NAME,
        "sessao_dias": settings.SESSION_COOKIE_AGE // 86400, "csrf_dias": settings.CSRF_COOKIE_AGE // 86400,
        "consentimento_dias": CONSENTIMENTO_DIAS, "metricas_dias": settings.OWNPAPER_ANALYTICS_RETENCAO_DIAS,
        "prazo_exclusao": settings.OWNPAPER_PRIVACIDADE_PRAZO_DIAS,
        "controlador_privacidade": settings.OWNPAPER_PRIVACIDADE_CONTROLADOR,
        "contato_privacidade": settings.OWNPAPER_PRIVACIDADE_CONTATO,
        "complemento_privacidade": complementos.get("privacidade"),
        "complemento_termos": complementos.get("termos-de-uso") or complementos.get("termos"),
    })


def registrar_visita(request, caminho):
    if not (
        settings.OWNPAPER_ANALYTICS_ATIVO and request.method == "GET"
        and consentimento(request) == "todos" and not request.user.is_staff
    ):
        return False
    chave = request.session.get(SESSAO_VISITA)
    if not chave:
        chave = uuid4().hex
        request.session[SESSAO_VISITA] = chave
    dia = timezone.localdate()
    anonimizado = salted_hmac("ownpaper.visitas", f"{dia}:{chave}", algorithm="sha256").hexdigest()
    try:
        with transaction.atomic():
            _, criada = VisitaPublica.objects.get_or_create(dia=dia, caminho=caminho[:500], visitante=anonimizado)
    except DatabaseError:
        logger.warning("Não foi possível registrar a visita.")
        return False
    return criada


class MetricasMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        resposta = self.get_response(request)
        rota = getattr(request, "resolver_match", None)
        if (
            resposta.status_code == 200 and rota and rota.namespace == "editorial" and rota.url_name in PAGINAS
        ):
            registrar_visita(request, request.path_info)
        return resposta


@painel_required
@require_safe
def metricas(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    form = PeriodoForm(request.GET)
    dias = form.cleaned_data.get("dias") if form.is_valid() else None
    inicio = timezone.localdate() - timedelta(days=(dias or 30) - 1)
    registros = VisitaPublica.objects.filter(dia__gte=inicio)
    por_pagina = registros.values("caminho").annotate(visitas=Count("pk")).order_by("-visitas", "caminho")[:50]
    return render(request, "editorial/metricas.html", {
        "form": form, "por_pagina": por_pagina, "total": registros.count(),
    })


def limpar_visitas():
    inicio = timezone.localdate() - timedelta(days=settings.OWNPAPER_ANALYTICS_RETENCAO_DIAS - 1)
    return VisitaPublica.objects.filter(dia__lt=inicio).delete()[0]
