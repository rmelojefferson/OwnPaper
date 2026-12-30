from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Avg, Count
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe

from .auditoria import registrar
from .contas import painel_required
from .leitores import SolicitarAcessoForm, exigencia, leitor_atual
from .limites import consumir
from .models import Avaliacao, Comentario, Publicacao
from .rede import ip_da_requisicao

Estado = Comentario.Estado


class ComentarioForm(forms.Form):
    texto = forms.CharField(label="Comentário", max_length=4000, widget=forms.Textarea(attrs={"rows": 4}))
    resposta_a = forms.ModelChoiceField(
        label="Em resposta a", required=False, queryset=Comentario.objects.none(),
    )

    def __init__(self, *args, publicacao, **kwargs):
        super().__init__(*args, **kwargs)
        ids = _publicos(publicacao).order_by("-pk").values("pk")[:50]
        self.fields["resposta_a"].queryset = _publicos(publicacao).filter(pk__in=ids).order_by("-pk")
        self.fields["resposta_a"].label_from_instance = lambda item: f"{item.autor.nome_publico if item.autor else 'Leitor'} · {item.texto[:55]}"


class AvaliacaoForm(forms.Form):
    nota = forms.TypedChoiceField(
        choices=[(valor, f"{valor / 2:g}".replace(".", ",")) for valor in range(2, 11)],
        coerce=int,
        label="Nota",
    )


def _publicos(publicacao):
    return publicacao.comentarios.filter(estado=Estado.APROVADO).select_related("autor", "resposta_a", "resposta_a__autor")


def contexto(request, publicacao):
    publicos = _publicos(publicacao)
    pagina = Paginator(publicos, 20).get_page(request.GET.get("comentarios"))
    estatistica = publicacao.avaliacoes.aggregate(media=Avg("nota"), quantidade=Count("pk"))
    media = estatistica["media"] / 2 if estatistica["media"] is not None else None
    leitor = leitor_atual(request)
    nota = publicacao.avaliacoes.filter(autor=leitor).values_list("nota", flat=True).first() if leitor else None
    return {
        "leitor": leitor,
        "comentarios": pagina,
        "media_avaliacao": media,
        "estrelas_media": [round(100 * min(1, max(0, (media or 0) - i))) for i in range(5)],
        "total_avaliacoes": estatistica["quantidade"],
        "comentario_form": ComentarioForm(publicacao=publicacao) if leitor and _comentarios_ativos(publicacao) else None,
        "avaliacao_form": AvaliacaoForm(initial={"nota": nota}) if leitor else None,
        "nota_leitor": nota,
        "form_acesso_leitor": None if leitor else SolicitarAcessoForm(),
        "quiz_requer_leitor": settings.OWNPAPER_QUIZ_REQUER_LOGIN,
        "comentarios_ativos": _comentarios_ativos(publicacao),
    }


def _comentarios_ativos(publicacao):
    return settings.OWNPAPER_COMENTARIOS_ATIVOS and publicacao.versao_publica.comentarios_habilitados


def _publicacao(slug):
    return get_object_or_404(
        Publicacao.objects.filter(versao_publica__isnull=False).select_related("versao_publica"),
        slug=slug,
    )


@require_POST
def comentar(request, slug):
    publicacao = _publicacao(slug)
    if not _comentarios_ativos(publicacao):
        raise Http404
    leitor = leitor_atual(request)
    if leitor is None:
        return exigencia(request, destino=publicacao.get_absolute_url())
    form = ComentarioForm(request.POST, publicacao=publicacao)
    if form.is_valid() and consumir("comentario", ip_da_requisicao(request), leitor.email):
        Comentario.objects.create(publicacao=publicacao, autor=leitor, **form.cleaned_data)
        messages.success(request, "Comentário enviado para moderação.")
    else:
        messages.error(request, "Confira o comentário ou aguarde alguns minutos para enviar novamente.")
    return redirect(publicacao.get_absolute_url() + "#comentarios")


@require_POST
def avaliar(request, slug):
    publicacao = _publicacao(slug)
    leitor = leitor_atual(request)
    if leitor is None:
        return exigencia(request, destino=publicacao.get_absolute_url() + "#avaliacao-publicacao")
    form = AvaliacaoForm(request.POST)
    if form.is_valid() and consumir("avaliacao", ip_da_requisicao(request), leitor.email, limite_ip=60, limite_email=20):
        Avaliacao.objects.update_or_create(
            publicacao=publicacao, autor=leitor, defaults={"nota": form.cleaned_data["nota"]},
        )
        messages.success(request, "Avaliação registrada.")
    else:
        messages.error(request, "Confira a nota ou aguarde alguns minutos para avaliar novamente.")
    return redirect(publicacao.get_absolute_url() + "#avaliacao-publicacao")


@painel_required
@require_safe
def lista(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    estado = request.GET.get("estado", Estado.PENDENTE)
    resultado = Comentario.objects.select_related("autor", "publicacao").order_by("-pk")
    if estado in Estado.values:
        resultado = resultado.filter(estado=estado)
    return render(request, "editorial/comentarios_painel.html", {
        "pagina": Paginator(resultado, 30).get_page(request.GET.get("page")),
        "estado": estado,
        "estados": Estado.choices,
    })


@transaction.atomic
def _moderar(usuario, pk, decisao):
    comentario = get_object_or_404(Comentario.objects.select_for_update(), pk=pk)
    if decisao == Estado.APROVADO and comentario.resposta_a_id and not Comentario.objects.filter(
        pk=comentario.resposta_a_id, estado=Estado.APROVADO,
    ).exists():
        raise ValidationError("O comentário de origem precisa estar aprovado.")
    comentario.estado = decisao
    comentario.moderado_por = usuario
    comentario.moderado_em = timezone.now()
    comentario.save(update_fields=["estado", "moderado_por", "moderado_em"])
    registrar(f"comentario_{decisao}", usuario=usuario, alvo=comentario)


@painel_required
@require_POST
def moderar(request, pk):
    decisao = request.POST.get("decisao")
    if not request.user.is_superuser or decisao not in {Estado.APROVADO, Estado.RECUSADO}:
        raise PermissionDenied
    try:
        _moderar(request.user, pk, decisao)
    except ValidationError as erro:
        messages.error(request, erro.messages[0])
    else:
        messages.success(request, "Decisão registrada.")
    return redirect("editorial:comentarios_painel")
