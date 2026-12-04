import csv
from uuid import uuid4

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_safe

from .auditoria import registrar
from .contas import painel_required
from .exportacoes import celula_segura
from .indexador import ler_csv
from .models import EventoNewsletter, InscritoNewsletter

COLUNAS = ("email", "origem", "ativo", "consentimento")
EXEMPLO = ("pessoa@example.test", "cadastro_exemplo", "0", "0")


class ImportarForm(forms.Form):
    arquivo = forms.FileField(label="Arquivo CSV", widget=forms.ClearableFileInput(attrs={"accept": ".csv,text/csv"}))
    consentimento_registrado = forms.BooleanField(
        label="Confirmo que há registro de consentimento para os endereços indicados como ativos.",
    )


def _booleano(valor):
    valor = valor.lower()
    if valor in {"1", "sim", "true"}:
        return True
    if valor in {"0", "não", "nao", "false", ""}:
        return False
    raise ValidationError("os campos ativo e consentimento devem ser 0 ou 1.")


def _ler_linha(colunas, campos):
    if len(campos) != len(COLUNAS):
        raise ValidationError("quantidade incorreta de colunas.")
    dados = {chave: valor.strip() for chave, valor in zip(colunas, campos)}
    email = dados["email"].casefold()
    validate_email(email)
    origem = dados["origem"]
    if len(origem) > 100 or not all(char.isprintable() for char in origem):
        raise ValidationError("origem inválida.")
    consentimento = _booleano(dados["consentimento"])
    ativo = _booleano(dados["ativo"])
    if ativo and not consentimento:
        raise ValidationError("uma inscrição ativa requer consentimento.")
    return email, origem, ativo, consentimento


@transaction.atomic
def _importar(usuario, colunas, registros):
    total = 0
    avisos = []
    for numero, campos in registros:
        if tuple(campos) == EXEMPLO:
            continue
        try:
            email, origem, ativo, consentimento = _ler_linha(colunas, campos)
        except ValidationError as erro:
            avisos.append(f"Linha {numero}. {erro.messages[0]}")
            continue
        inscrito, novo = InscritoNewsletter.objects.select_for_update().get_or_create(
            email=email,
            defaults={
                "ativo": ativo, "consentimento": consentimento, "origem": origem,
                "confirmado_em": timezone.now() if ativo else None,
            },
        )
        if not novo and ativo and not inscrito.ativo:
            avisos.append(f"Linha {numero}. A inscrição existente requer confirmação do titular.")
            continue
        if not novo:
            mudou = inscrito.ativo != ativo or inscrito.consentimento != consentimento
            inscrito.ativo = ativo
            inscrito.consentimento = consentimento
            inscrito.origem = origem
            if mudou:
                inscrito.revisao = uuid4()
                if not ativo:
                    inscrito.confirmado_em = None
            inscrito.save()
        EventoNewsletter.objects.create(inscrito=inscrito, tipo="importacao_csv")
        total += 1
    registrar("newsletter_importou_csv", usuario=usuario, detalhes=f"{total} inscrições")
    return total, avisos


@painel_required
@require_http_methods(["GET", "POST"])
def importar(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    form = ImportarForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            colunas, linhas = ler_csv(form.cleaned_data["arquivo"], colunas=COLUNAS)
            total, avisos = _importar(request.user, colunas, linhas)
        except ValidationError as erro:
            form.add_error("arquivo", erro)
        else:
            messages.success(request, f"{total} inscrições processadas.")
            for aviso in avisos[:10]:
                messages.warning(request, aviso)
            if len(avisos) > 10:
                messages.warning(request, f"{len(avisos) - 10} avisos adicionais.")
            return redirect("editorial:newsletter_painel")
    return render(request, "editorial/newsletter_importar.html", {"form": form})


@painel_required
@require_safe
def exportar(request, *, modelo=False):
    if not request.user.is_superuser:
        raise PermissionDenied
    resposta = HttpResponse(content_type="text/csv; charset=utf-8")
    nome = "modelo_newsletter.csv" if modelo else "newsletter.csv"
    resposta.headers["Content-Disposition"] = f'attachment; filename="{nome}"'
    writer = csv.writer(resposta)
    writer.writerow(COLUNAS)
    if modelo:
        writer.writerow(EXEMPLO)
    else:
        for dados in InscritoNewsletter.objects.values_list(*COLUNAS).iterator():
            email, origem, ativo, consentimento = dados
            writer.writerow([celula_segura(email), celula_segura(origem), int(ativo), int(consentimento)])
    return resposta
