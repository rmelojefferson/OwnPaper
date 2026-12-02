import logging
from datetime import timedelta
from uuid import uuid4

from django import forms
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError
from django.db.models import Count
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_safe

from .contas import painel_required
from .models import VisitaPublica

logger = logging.getLogger(__name__)
COOKIE = "ownpaper_consentimento_v1"
SESSAO_VISITA = "ownpaper_visita"
OPCOES = {"essencial", "todos"}
PAGINAS = {
    "home", "publicacoes", "publicacao", "institucional", "autor", "categoria", "tag",
    "indexador", "indexador_registro", "quiz_estudo", "contato", "newsletter",
}


class PeriodoForm(forms.Form):
    dias = forms.TypedChoiceField(
        label="Período", choices=[(7, "7 dias"), (30, "30 dias"), (90, "90 dias")], coerce=int, required=False,
    )


def consentimento(request):
    escolha = request.COOKIES.get(COOKIE)
    return escolha if escolha in OPCOES else ""


@require_http_methods(["GET", "POST"])
def preferencias(request):
    if request.method == "POST":
        escolha = request.POST.get("escolha")
        if escolha in OPCOES:
            destino = request.POST.get("next", "")
            if not destino.startswith("/") or not url_has_allowed_host_and_scheme(destino, allowed_hosts=set()):
                destino = reverse("editorial:preferencias_privacidade")
            resposta = redirect(destino)
            resposta.status_code = 303
            resposta.set_cookie(
                COOKIE, escolha, max_age=180 * 24 * 60 * 60, httponly=True,
                secure=settings.SESSION_COOKIE_SECURE, samesite="Lax",
            )
            if escolha == "essencial":
                request.session.pop(SESSAO_VISITA, None)
            return resposta
    return render(request, "editorial/privacidade.html", {"escolha_atual": consentimento(request)})


def _visita(request):
    chave = request.session.get(SESSAO_VISITA)
    if not chave:
        chave = uuid4().hex
        request.session[SESSAO_VISITA] = chave
    dia = timezone.localdate()
    anonimizado = salted_hmac("ownpaper.visitas", f"{dia}:{chave}", algorithm="sha256").hexdigest()
    VisitaPublica.objects.get_or_create(dia=dia, caminho=request.path[:255], visitante=anonimizado)


class MetricasMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        resposta = self.get_response(request)
        rota = getattr(request, "resolver_match", None)
        if (
            settings.OWNPAPER_ANALYTICS_ATIVO and resposta.status_code == 200 and request.method == "GET"
            and rota and rota.namespace == "editorial" and rota.url_name in PAGINAS
            and consentimento(request) == "todos" and not request.user.is_staff
        ):
            try:
                _visita(request)
            except DatabaseError:
                logger.warning("Não foi possível registrar a visita.")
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
