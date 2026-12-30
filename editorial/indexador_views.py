from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_safe

from . import busca as busca_publica
from . import indexador
from .auditoria import registrar
from .contas import painel_required
from .limites import limitar_exportacao_publica
from .models import ImportacaoIndexador, RegistroIndexador
from .paginacao import pagina_de
from .siteconfig import pagina_funcional


def _form_registros(request):
    form = indexador.BuscaIndexadorForm(request.GET)
    dados = form.cleaned_data if form.is_valid() else {}
    return form, indexador.procurar(dados, request.GET)


@require_safe
def busca(request):
    form, registros = _form_registros(request)
    pagina = pagina_funcional(request, "indexador")
    termos = busca_publica.termos_avancados(request.GET)
    return render(request, "editorial/indexador.html", {
        "form": form,
        "pagina": pagina_de(request, registros, tamanho=pagina.get("itens_por_pagina", 25)),
        "titulo": "Indexador", "pagina_funcional": pagina,
        "indexador_slug": settings.OWNPAPER_INDEXADOR_SLUG,
        "termos": termos,
        "avancada": any(termo for _, termo, _ in termos),
    })


def _validar_slug_site(page_slug):
    if page_slug != settings.OWNPAPER_INDEXADOR_SLUG:
        raise Http404


@require_safe
def registro(request, page_slug, slug):
    _validar_slug_site(page_slug)
    item = get_object_or_404(RegistroIndexador.objects.prefetch_related("autores"), slug=slug, ativo=True)
    return render(request, "editorial/registro.html", {"item": item})


@require_safe
def exportar(request, page_slug):
    _validar_slug_site(page_slug)
    bloqueio = limitar_exportacao_publica(request, "exportacao_csv", 10)
    if bloqueio is not None:
        return bloqueio
    query = request.GET.copy()
    if query.get("escopo") == "todos":
        query.clear()
    form = indexador.BuscaIndexadorForm(query)
    dados = form.cleaned_data if form.is_valid() else {}
    return indexador.exportar(indexador.procurar(dados, query), publico=True)


def _checar_admin(request):
    if not request.user.is_superuser:
        raise PermissionDenied


@painel_required
@require_http_methods(["GET", "POST"])
def painel_indexador(request):
    _checar_admin(request)
    form = indexador.ImportarIndexadorForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            resultado, avisos = indexador.importar_csv(request.user, form.cleaned_data["arquivo_csv"])
        except ValidationError as erro:
            form.add_error("arquivo_csv", erro)
        else:
            messages.success(
                request,
                f"{resultado.criados} criados, {resultado.atualizados} atualizados, {resultado.ignorados} ignorados.",
            )
            for aviso in avisos[:10]:
                messages.warning(request, aviso)
            if len(avisos) > 10:
                messages.warning(request, f"{len(avisos) - 10} avisos adicionais.")
            return redirect("editorial:indexador_painel")
    return render(request, "editorial/indexador_painel.html", {
        "form": form,
        "pagina": pagina_de(request, RegistroIndexador.objects.all()),
        "importacoes": ImportacaoIndexador.objects.select_related("usuario")[:10],
    })


@painel_required
@require_http_methods(["GET", "POST"])
def editar_registro(request, pk=None):
    _checar_admin(request)
    dados = request.POST if request.method == "POST" else None
    with transaction.atomic():
        if dados is not None:
            indexador.bloquear_registros()
        registro = get_object_or_404(RegistroIndexador, pk=pk) if pk else RegistroIndexador()
        form = indexador.RegistroForm(dados, instance=registro)
        autores = indexador.AutoresRegistroFormSet(dados, instance=registro)
        if dados is not None and form.is_valid() and autores.is_valid():
            try:
                with transaction.atomic():
                    if pk is None:
                        registro.slug = indexador.slug_disponivel(form.cleaned_data["titulo"])
                    form.save()
                    autores.save()
                    registrar("registro_indexador_editado" if pk else "registro_indexador_criado",
                              usuario=request.user, alvo=registro)
            except IntegrityError:
                form.add_error(None, "Há um conflito com outro registro. Confira o DOI e tente novamente.")
            else:
                messages.success(request, "Registro bibliográfico salvo.")
                return redirect("editorial:indexador_editar", pk=registro.pk)
    return render(request, "editorial/indexador_editar.html", {"form": form, "autores": autores, "registro": registro})


@painel_required
@require_safe
def csv_painel(request, *, modelo=False):
    _checar_admin(request)
    if modelo:
        return indexador.exportar()
    return indexador.exportar(indexador.procurar({}, {}, todos=True))
