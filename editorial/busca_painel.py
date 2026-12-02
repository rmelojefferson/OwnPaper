from django import forms
from django.contrib.auth import get_user_model
from django.db.models import Q
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_safe

from .contas import painel_required
from .models import ArquivoMidia, MensagemContato, PaginaInstitucional, PerguntaQuiz, Submissao
from .paginacao import pagina_de
from .permissoes import GRUPO_AUTOR, GRUPO_OPERADOR, GRUPO_REVISOR, publicacoes_visiveis, tem_papel


def _fontes(user):
    autor = tem_papel(user, GRUPO_AUTOR)
    revisor = tem_papel(user, GRUPO_REVISOR)
    operador = tem_papel(user, GRUPO_OPERADOR)
    fontes = {
        "publicacoes": (
            "Publicações", publicacoes_visiveis(user), "versao_atual__titulo", "responsavel",
            "atualizada_em", "editorial:detalhe_painel",
        ),
    }
    if autor or revisor:
        midias = ArquivoMidia.objects.filter(confidencial=False)
        perguntas = PerguntaQuiz.objects.all()
        if not revisor:
            midias = midias.filter(Q(autor=user) | Q(situacao=ArquivoMidia.Situacao.APROVADA))
            perguntas = perguntas.filter(Q(criada_por=user) | Q(estado=PerguntaQuiz.Estado.APROVADA))
        fontes.update({
            "midia": ("Mídia", midias, "titulo", "autor", "enviada_em", "editorial:midia_detalhe"),
            "quiz": ("Quiz", perguntas, "enunciado", "criada_por", "atualizada_em", "editorial:quiz_pergunta"),
        })
    if operador:
        contatos = MensagemContato.objects.all() if user.is_superuser else MensagemContato.objects.filter(responsavel=user)
        fontes["contato"] = ("Contato", contatos, "assunto", "responsavel", "criada_em", "editorial:contato_detalhe")
    if revisor:
        fontes["submissoes"] = (
            "Submissões", Submissao.objects.all(), "titulo", "decidida_por", "criada_em", "editorial:submissao_detalhe",
        )
    if user.is_superuser:
        fontes["paginas"] = (
            "Páginas", PaginaInstitucional.objects.all(), "versao_atual__titulo", "versao_atual__criada_por",
            "atualizada_em", "editorial:pagina_editar",
        )
        fontes["usuarios"] = (
            "Usuários", get_user_model().objects.filter(is_staff=True, is_superuser=False),
            "username", "pk", "date_joined", "editorial:usuario_editar",
        )
    return fontes


class BuscaAdminForm(forms.Form):
    q = forms.CharField(label="Buscar no painel", max_length=180, required=False)
    tipo = forms.ChoiceField(label="Área", required=False)
    meus = forms.BooleanField(label="Meus itens", required=False)
    de = forms.DateField(label="De", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    ate = forms.DateField(label="Até", required=False, widget=forms.DateInput(attrs={"type": "date"}))

    def __init__(self, *args, fontes, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["tipo"].choices = [("", "Todas"), *((chave, fonte[0]) for chave, fonte in fontes.items())]


def _pesquisar(fontes, dados, user):
    itens = []
    for chave, fonte in fontes.items():
        if dados["tipo"] and dados["tipo"] != chave:
            continue
        rotulo, queryset, titulo, autor, data, rota = fonte
        if dados["q"]:
            queryset = queryset.filter(**{f"{titulo}__icontains": dados["q"]})
        if dados["meus"]:
            queryset = queryset.filter(**{autor: user.pk})
        de, ate = dados["de"], dados["ate"]
        if de and ate:
            de, ate = sorted((de, ate))
        if de:
            queryset = queryset.filter(**{f"{data}__date__gte": de})
        if ate:
            queryset = queryset.filter(**{f"{data}__date__lte": ate})
        for pk, nome, instante in queryset.order_by(f"-{data}", "-pk").values_list("pk", titulo, data)[:60]:
            itens.append({
                "rotulo": rotulo, "nome": nome or rotulo,
                "instante": instante, "url": reverse(rota, args=[pk]),
            })
    return sorted(itens, key=lambda item: item["instante"], reverse=True)


@painel_required
@require_safe
def busca(request):
    fontes = _fontes(request.user)
    form = BuscaAdminForm(request.GET, fontes=fontes)
    executada = form.is_valid() and any(form.cleaned_data.values())
    resultados = _pesquisar(fontes, form.cleaned_data, request.user) if executada else []
    return render(request, "editorial/busca_painel.html", {
        "form": form, "executada": executada, "pagina": pagina_de(request, resultados),
    })
