from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_safe

from .auditoria import registrar
from .contas import painel_required
from .enderecos import validar_caminho
from .html import sanitizar_html
from .models import ArquivoMidia, PaginaInstitucional, VersaoInstitucional
from .paginacao import pagina_de
from .widgets import EditorTexto



class PaginaForm(forms.ModelForm):
    caminho = forms.CharField(
        label="Endereço", max_length=255, help_text="Use segmentos separados por barra, por exemplo, sobre/equipe.",
    )
    versao = forms.IntegerField(widget=forms.HiddenInput, required=False)

    class Meta:
        model = VersaoInstitucional
        fields = ("titulo", "resumo", "corpo", "imagem_capa", "seo_titulo", "seo_descricao")
        widgets = {
            "resumo": EditorTexto("Resumo", rows=3),
            "corpo": EditorTexto("Conteúdo da página", rows=12),
            "seo_descricao": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, pagina=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["imagem_capa"].label = "Imagem de capa"
        self.fields["imagem_capa"].queryset = ArquivoMidia.objects.filter(
            tipo=ArquivoMidia.Tipo.IMAGEM, situacao=ArquivoMidia.Situacao.APROVADA, confidencial=False,
        )
        if pagina is not None:
            atual = pagina.versao_atual
            self.initial.update({campo: getattr(atual, campo) for campo in self.Meta.fields})
            self.initial.update(caminho=pagina.caminho, versao=atual.pk)
            self.fields["caminho"].disabled = True
            self.fields["versao"].required = True
        self.order_fields(["titulo", "caminho"])

    def clean_caminho(self):
        caminho = validar_caminho(self.cleaned_data["caminho"])
        if not self.fields["caminho"].disabled and PaginaInstitucional.objects.filter(caminho=caminho).exists():
            raise ValidationError("Este endereço já está em uso.")
        return caminho

    def clean_resumo(self):
        return sanitizar_html(self.cleaned_data["resumo"])

    def clean_corpo(self):
        return sanitizar_html(self.cleaned_data["corpo"])


def _checar_admin(request):
    if not request.user.is_superuser:
        raise PermissionDenied


@painel_required
@require_safe
def lista(request):
    _checar_admin(request)
    paginas = PaginaInstitucional.objects.select_related("versao_atual", "versao_publica")
    termo = request.GET.get("q", "").strip()[:150]
    if termo:
        paginas = paginas.filter(Q(caminho__icontains=termo) | Q(versao_atual__titulo__icontains=termo))
    return render(request, "editorial/paginas.html", {"pagina_obj": pagina_de(request, paginas), "termo": termo})


def _verificar_versao(pagina, form):
    if pagina.versao_atual_id != form.cleaned_data["versao"]:
        raise ValidationError("Esta página foi alterada. Reabra a edição para continuar.")


@transaction.atomic
def _salvar(pk, form, autor, acao):
    if pk is None:
        pagina = PaginaInstitucional.objects.create(caminho=form.cleaned_data["caminho"])
    else:
        pagina = get_object_or_404(PaginaInstitucional.objects.select_for_update(), pk=pk)
        _verificar_versao(pagina, form)

    if acao == "despublicar":
        if not pagina.versao_publica_id:
            raise ValidationError("A página já está fora do ar.")
        pagina.versao_publica = None
    else:
        versao = form.save(commit=False)
        versao.pagina = pagina
        versao.criada_por = autor
        versao.save()
        pagina.versao_atual = versao
        if acao == "publicar":
            pagina.versao_publica = versao
    pagina.save()
    registrar(f"pagina_{acao}", usuario=autor, alvo=pagina)
    return pagina


@painel_required
@require_http_methods(["GET", "POST"])
def editar(request, pk=None):
    _checar_admin(request)
    pagina = None if pk is None else get_object_or_404(
        PaginaInstitucional.objects.select_related("versao_atual"), pk=pk,
    )
    form = PaginaForm(request.POST or None, pagina=pagina)
    if request.method == "POST" and form.is_valid():
        acao = request.POST.get("acao", "salvar")
        if acao not in {"salvar", "publicar", "despublicar"}:
            raise PermissionDenied
        try:
            salva = _salvar(pk, form, request.user, acao)
        except ValidationError as erro:
            form.add_error(None, erro)
        except IntegrityError:
            if pk is not None or not PaginaInstitucional.objects.filter(caminho=form.cleaned_data["caminho"]).exists():
                raise
            form.add_error("caminho", "Este endereço já está em uso.")
        else:
            messages.success(request, "Página atualizada.")
            return redirect("editorial:pagina_editar", pk=salva.pk)

    return render(request, "editorial/pagina_editar.html", {"pagina": pagina, "form": form})


@require_safe
def publica(request, caminho):
    pagina = get_object_or_404(
        PaginaInstitucional.objects.filter(versao_publica__isnull=False).select_related("versao_publica__imagem_capa"),
        caminho=caminho,
    )
    versao = pagina.versao_publica
    return render(request, "editorial/pagina.html", {
        "versao": versao,
        "resumo": sanitizar_html(versao.resumo),
        "corpo": sanitizar_html(versao.corpo),
    })
