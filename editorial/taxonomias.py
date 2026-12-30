from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.text import slugify
from django.views.decorators.http import require_http_methods, require_safe

from .auditoria import registrar
from .contas import painel_required
from .models import Categoria, Tag
from .permissoes import GRUPO_AUTOR, GRUPO_REVISOR, tem_papel
from .paginacao import pagina_de

TIPOS = {"categoria": (Categoria, "Categorias"), "tag": (Tag, "Tags")}


def _tipo(tipo):
    if tipo not in TIPOS:
        raise Http404
    return TIPOS[tipo]


class TermoForm(forms.Form):
    nome = forms.CharField(label="Nome", max_length=160)
    descricao = forms.CharField(label="Descrição", required=False, widget=forms.Textarea(attrs={"rows": 4}))

    def clean_nome(self):
        nome = self.cleaned_data["nome"]
        if not slugify(nome):
            raise forms.ValidationError("Informe um nome que contenha letras ou números.")
        return nome


def _permissoes(user):
    pode_criar = tem_papel(user, GRUPO_AUTOR)
    pode_decidir = tem_papel(user, GRUPO_REVISOR)
    if not pode_criar and not pode_decidir:
        raise PermissionDenied
    return pode_criar, pode_decidir


@painel_required
@require_safe
def lista(request, tipo):
    pode_criar, pode_decidir = _permissoes(request.user)
    modelo, titulo = _tipo(tipo)
    queryset = modelo.objects.all()
    if not pode_decidir:
        queryset = queryset.filter(criada_por=request.user)
    termo = request.GET.get("q", "").strip()[:150]
    if termo:
        queryset = queryset.filter(Q(nome__icontains=termo) | Q(slug__icontains=termo))
    return render(request, "editorial/taxonomias.html", {
        "pagina": pagina_de(request, queryset),
        "tipo": tipo,
        "titulo": titulo,
        "pode_criar": pode_criar,
        "pode_decidir": pode_decidir,
        "termo": termo,
    })


@transaction.atomic
def _criar(modelo, usuario, dados):
    novo = modelo.objects.create(
        **dados,
        slug=slugify(dados["nome"]),
        criada_por=usuario,
        situacao=modelo.Situacao.APROVADA if usuario.is_superuser else modelo.Situacao.PENDENTE,
    )
    registrar("taxonomia_criada", usuario=usuario, alvo=novo)
    return novo


@transaction.atomic
def _decidir(modelo, pk, usuario, acao):
    termo = get_object_or_404(modelo.objects.select_for_update(), pk=pk)
    if termo.situacao != modelo.Situacao.PENDENTE:
        raise ValidationError("Este registro já recebeu uma decisão.")
    if termo.criada_por_id == usuario.pk and not usuario.is_superuser:
        raise PermissionDenied
    termo.situacao = modelo.Situacao.APROVADA if acao == "aprovar" else modelo.Situacao.REJEITADA
    termo.save(update_fields=["situacao"])
    registrar(f"taxonomia_{termo.situacao}", usuario=usuario, alvo=termo)


@painel_required
@require_http_methods(["POST", "GET"])
def criar(request, tipo):
    pode_criar, _ = _permissoes(request.user)
    if not pode_criar:
        raise PermissionDenied
    modelo, titulo = _tipo(tipo)
    form = TermoForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            _criar(modelo, request.user, form.cleaned_data)
        except IntegrityError:
            if not modelo.objects.filter(slug=slugify(form.cleaned_data["nome"])).exists():
                raise
            form.add_error("nome", "Já existe um termo com esse endereço.")
        else:
            messages.success(request, "Termo cadastrado.")
            return redirect("editorial:taxonomias", tipo=tipo)
    return render(request, "editorial/taxonomia_criar.html", {"form": form, "tipo": tipo, "titulo": titulo})


@painel_required
@require_http_methods(["POST"])
def decidir(request, tipo, pk):
    _, pode_decidir = _permissoes(request.user)
    acao = request.POST.get("acao")
    if not pode_decidir or acao not in {"aprovar", "rejeitar"}:
        raise PermissionDenied

    modelo, _ = _tipo(tipo)
    try:
        _decidir(modelo, pk, request.user, acao)
    except ValidationError as erro:
        messages.error(request, erro.messages[0])
    else:
        messages.success(request, "Decisão registrada.")
    return redirect("editorial:taxonomias", tipo=tipo)
