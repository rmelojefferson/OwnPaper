from uuid import uuid4

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from .auditoria import registrar
from .contas import painel_required
from .leitores import exigencia, leitor_atual
from .models import Categoria, OpcaoQuiz, PerguntaQuiz, Publicacao, RespostaQuiz, SessaoQuiz, Tag
from .siteconfig import pagina_funcional
from .permissoes import GRUPO_AUTOR, GRUPO_REVISOR, tem_papel
from .paginacao import pagina_de

Estado = PerguntaQuiz.Estado
CHAVE_NAVEGADOR = "ownpaper_quiz_navegador"


class QuestaoForm(forms.ModelForm):
    class Meta:
        model = PerguntaQuiz
        fields = ["enunciado", "explicacao", "categoria", "tags", "exigir_todas_corretas"]
        labels = {"enunciado": "Pergunta", "explicacao": "Explicação"}
        widgets = {"explicacao": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["categoria"].queryset = Categoria.objects.filter(situacao=Categoria.Situacao.APROVADA)
        self.fields["tags"].queryset = Tag.objects.filter(situacao=Tag.Situacao.APROVADA)


class OpcaoForm(forms.Form):
    texto = forms.CharField(label="Alternativa", max_length=500)
    correta = forms.BooleanField(label="Correta", required=False)


class BaseOpcoes(forms.BaseFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        preenchidas = [form.cleaned_data for form in self.forms if form.cleaned_data and not form.cleaned_data.get("DELETE")]
        if not any(opcao["correta"] for opcao in preenchidas):
            raise forms.ValidationError("Marque pelo menos uma alternativa como correta.")
        textos = {opcao["texto"].casefold() for opcao in preenchidas}
        if len(textos) != len(preenchidas):
            raise forms.ValidationError("Use alternativas diferentes.")


OpcoesFormSet = forms.formset_factory(
    OpcaoForm, formset=BaseOpcoes, min_num=2, max_num=8, extra=2,
    validate_min=True, validate_max=True, can_delete=True,
)


class EstudoForm(forms.Form):
    categoria = forms.ModelChoiceField(label="Categoria", queryset=Categoria.objects.none(), required=False)
    quantidade = forms.TypedChoiceField(choices=[(5, "5"), (10, "10"), (20, "20")], coerce=int, initial=10)

    def __init__(self, *args, quantidade_padrao=10, **kwargs):
        super().__init__(*args, **kwargs)
        campo = self.fields["quantidade"]
        campo.choices = [(numero, str(numero)) for numero in sorted({5, 10, 20, quantidade_padrao})]
        campo.initial = quantidade_padrao
        self.fields["categoria"].queryset = Categoria.objects.filter(
            pk__in=PerguntaQuiz.objects.filter(estado=Estado.APROVADA, ativa=True).values("categoria"),
        )


def _permissoes(user):
    autor = tem_papel(user, GRUPO_AUTOR)
    revisor = tem_papel(user, GRUPO_REVISOR)
    if not autor and not revisor:
        raise PermissionDenied
    return autor, revisor


@painel_required
@require_safe
def catalogo(request):
    autor, revisor = _permissoes(request.user)
    termos = request.GET.get("q", "").strip()[:140]
    estado = request.GET.get("estado")
    perguntas = PerguntaQuiz.objects.select_related("categoria").annotate(usos=Count("versaopublicacao", distinct=True))
    if autor and not revisor:
        perguntas = perguntas.filter(Q(estado=Estado.APROVADA) | Q(criada_por=request.user))
    if termos:
        filtro = Q(enunciado__icontains=termos) | Q(explicacao__icontains=termos) | Q(categoria__nome__icontains=termos)
        if termos.isascii() and termos.isdigit() and len(termos) < 12:
            filtro |= Q(pk=int(termos))
        perguntas = perguntas.filter(filtro)
    if estado in Estado.values:
        perguntas = perguntas.filter(estado=estado)
    perguntas = perguntas.order_by("-atualizada_em", "-pk")
    return render(request, "editorial/quiz_catalogo.html", {
        "pagina": pagina_de(request, perguntas), "termo": termos, "estado": estado,
        "estados": Estado.choices, "pode_criar": autor, "pode_decidir": revisor,
    })


@transaction.atomic
def _criar_pergunta(form, opcoes, user):
    pergunta = form.save(commit=False)
    pergunta.criada_por = user
    if user.is_superuser:
        pergunta.estado = Estado.APROVADA
        pergunta.decidida_por = user
        pergunta.decidida_em = timezone.now()
    pergunta.save()
    form.save_m2m()
    linhas = [dados for dados in opcoes.cleaned_data if dados and not dados.get("DELETE")]
    OpcaoQuiz.objects.bulk_create([
        OpcaoQuiz(pergunta=pergunta, texto=dados["texto"], correta=dados["correta"], ordem=ordem)
        for ordem, dados in enumerate(linhas)
    ])
    registrar("quiz_pergunta_criada", usuario=user, alvo=pergunta)


@painel_required
@require_http_methods(["GET", "POST"])
def pergunta_nova(request):
    autor, _ = _permissoes(request.user)
    if not autor:
        raise PermissionDenied
    form = QuestaoForm(request.POST or None)
    opcoes = OpcoesFormSet(request.POST or None, prefix="opcoes")
    if request.method == "POST" and form.is_valid() and opcoes.is_valid():
        _criar_pergunta(form, opcoes, request.user)
        messages.success(request, "Pergunta cadastrada.")
        return redirect("editorial:quiz_catalogo")
    return render(request, "editorial/quiz_pergunta_nova.html", {"form": form, "opcoes": opcoes})


@transaction.atomic
def _decidir(pk, user, acao):
    pergunta = get_object_or_404(PerguntaQuiz.objects.select_for_update(), pk=pk)
    if acao in {"aprovar", "rejeitar"}:
        if pergunta.estado != Estado.PENDENTE:
            raise ValidationError("A pergunta já foi avaliada.")
        if pergunta.criada_por_id == user.pk and not user.is_superuser:
            raise PermissionDenied
        pergunta.estado = Estado.APROVADA if acao == "aprovar" else Estado.REJEITADA
        pergunta.decidida_por = user
        pergunta.decidida_em = timezone.now()
    elif acao in {"ativar", "inativar"}:
        if not user.is_superuser or pergunta.estado != Estado.APROVADA:
            raise PermissionDenied
        pergunta.ativa = acao == "ativar"
    else:
        raise PermissionDenied
    pergunta.save()
    registrar(f"quiz_pergunta_{acao}", usuario=user, alvo=pergunta)


@painel_required
@require_http_methods(["GET", "POST"])
def pergunta_detalhe(request, pk):
    autor, revisor = _permissoes(request.user)
    pergunta = get_object_or_404(PerguntaQuiz.objects.prefetch_related("opcoes", "tags"), pk=pk)
    if autor and not revisor and pergunta.criada_por_id != request.user.pk and pergunta.estado != Estado.APROVADA:
        raise Http404
    if request.method == "POST":
        if not revisor:
            raise PermissionDenied
        try:
            _decidir(pk, request.user, request.POST.get("acao"))
        except ValidationError as erro:
            messages.error(request, erro.messages[0])
        else:
            messages.success(request, "Decisão registrada.")
        return redirect("editorial:quiz_pergunta", pk=pk)
    usos = Publicacao.objects.filter(versao_publica__perguntas=pergunta).distinct()[:50]
    pode_decidir = revisor and (request.user.is_superuser or pergunta.criada_por_id != request.user.pk)
    return render(request, "editorial/quiz_pergunta.html", {
        "pergunta": pergunta, "usos": usos, "pode_decidir": pode_decidir,
    })


def _disponiveis():
    return PerguntaQuiz.objects.filter(ativa=True, estado=Estado.APROVADA).prefetch_related("opcoes")


def _quiz_habilitado():
    if not settings.OWNPAPER_QUIZ_ATIVO:
        raise Http404


def _criar_sessao(request, titulo, perguntas, leitor, publicacao=None):
    instantaneo = [
        {
            "enunciado": pergunta.enunciado,
            "explicacao": pergunta.explicacao,
            "opcoes": [{"texto": opcao.texto, "correta": opcao.correta} for opcao in pergunta.opcoes.all()],
            "todas": pergunta.exigir_todas_corretas,
        }
        for pergunta in perguntas
    ]
    if not instantaneo:
        return None
    navegador = None
    if leitor is None:
        navegador = request.session.get(CHAVE_NAVEGADOR) or str(uuid4())
        request.session[CHAVE_NAVEGADOR] = navegador
    return SessaoQuiz.objects.create(
        publicacao=publicacao, leitor=leitor, navegador=navegador, titulo=titulo, questoes=instantaneo,
    )


@never_cache
@require_http_methods(["GET", "POST"])
def estudo(request):
    _quiz_habilitado()
    leitor = leitor_atual(request)
    if request.method == "POST" and leitor is None and settings.OWNPAPER_QUIZ_REQUER_LOGIN:
        return exigencia(request)
    pagina = pagina_funcional(request, "quiz")
    form = EstudoForm(request.POST or None, quantidade_padrao=pagina.get("itens_por_sessao", 10))
    if request.method == "POST" and form.is_valid():
        perguntas = _disponiveis()
        categoria = form.cleaned_data["categoria"]
        if categoria:
            perguntas = perguntas.filter(categoria=categoria)
        sessao = _criar_sessao(request, "Quiz de estudo", perguntas.order_by("?")[:form.cleaned_data["quantidade"]], leitor)
        if sessao:
            return redirect("editorial:quiz_sessao", pk=sessao.pk)
        form.add_error(None, "Ainda não há perguntas disponíveis para esta seleção.")
    return render(request, "editorial/quiz_iniciar.html", {"form": form, "titulo": "Quiz de estudo", "pagina_funcional": pagina})


@never_cache
@require_http_methods(["GET", "POST"])
def iniciar_publicacao(request, slug):
    _quiz_habilitado()
    leitor = leitor_atual(request)
    publicacao = get_object_or_404(
        Publicacao.objects.filter(versao_publica__quiz_habilitado=True).select_related("versao_publica"),
        slug=slug,
    )
    if request.method == "POST" and leitor is None and settings.OWNPAPER_QUIZ_REQUER_LOGIN:
        return exigencia(request)
    versao = publicacao.versao_publica
    titulo = f"Quiz · {versao.titulo}"[:255]
    if request.method == "POST":
        perguntas = _disponiveis().filter(pk__in=versao.perguntas.values("pk"))[:100]
        sessao = _criar_sessao(request, titulo, perguntas, leitor, publicacao=publicacao)
        if sessao:
            return redirect("editorial:quiz_sessao", pk=sessao.pk)
        messages.error(request, "Ainda não há perguntas disponíveis para esta publicação.")
    return render(request, "editorial/quiz_iniciar.html", {"titulo": titulo, "artigo": publicacao})


def _minhas_sessoes(request):
    leitor = leitor_atual(request)
    if leitor is not None:
        return SessaoQuiz.objects.filter(leitor=leitor)
    if settings.OWNPAPER_QUIZ_REQUER_LOGIN:
        return SessaoQuiz.objects.none()
    navegador = request.session.get(CHAVE_NAVEGADOR)
    return SessaoQuiz.objects.filter(navegador=navegador) if navegador else SessaoQuiz.objects.none()


def _atualizar_sessao(sessao, escolha, acao):
    total = len(sessao.questoes)
    if acao != "finalizar" and sessao.proxima >= total:
        return
    if acao in {"responder", "pular"}:
        pergunta = sessao.questoes[sessao.proxima]
        marcadas = set(escolha)
        validas = set(range(len(pergunta["opcoes"])))
        if acao == "responder" and (not marcadas or not marcadas <= validas):
            raise ValidationError("Selecione uma ou mais alternativas.")
        corretas = {i for i, item in enumerate(pergunta["opcoes"]) if item["correta"]}
        acertou = marcadas == corretas if pergunta["todas"] else bool(marcadas and marcadas <= corretas)
        RespostaQuiz.objects.create(
            sessao=sessao, indice=sessao.proxima, marcadas=sorted(marcadas) if acao == "responder" else [],
            correta=acertou if acao == "responder" else None,
        )
        sessao.proxima += 1
    if acao == "finalizar" or sessao.proxima == total:
        sessao.finalizada_em = timezone.now()
    sessao.save(update_fields=["proxima", "finalizada_em"])


@never_cache
@require_http_methods(["GET", "POST"])
def sessao(request, pk):
    _quiz_habilitado()
    queryset = _minhas_sessoes(request)
    if request.method == "POST":
        acao = request.POST.get("acao")
        if acao not in {"responder", "pular", "finalizar"}:
            raise PermissionDenied
        try:
            with transaction.atomic():
                item = get_object_or_404(queryset.select_for_update(), pk=pk)
                if not item.finalizada_em and request.POST.get("indice") == str(item.proxima):
                    escolha = [int(valor) for valor in request.POST.getlist("escolha") if valor.isascii() and valor.isdigit() and len(valor) <= 3]
                    _atualizar_sessao(item, escolha, acao)
        except ValidationError as erro:
            messages.error(request, erro.messages[0])
        return redirect("editorial:quiz_sessao", pk=pk)

    item = get_object_or_404(queryset, pk=pk)
    total = len(item.questoes)
    if item.finalizada_em:
        respostas = {resposta.indice: resposta for resposta in item.respostas.all()}
        acertos = sum(resposta.correta is True for resposta in respostas.values())
        erros = sum(resposta.correta is False for resposta in respostas.values())
        dados = {
            "acertos": acertos, "erros": erros, "pulos": total - acertos - erros,
            "percentual": round(100 * acertos / total, 2),
        }
        revisao = [(pergunta, respostas.get(indice)) for indice, pergunta in enumerate(item.questoes)]
    else:
        dados = revisao = None
    return render(request, "editorial/quiz_sessao.html", {
        "sessao": item,
        "pergunta": None if dados else item.questoes[item.proxima],
        "total": total,
        "resultado": dados,
        "revisao": revisao,
    })
