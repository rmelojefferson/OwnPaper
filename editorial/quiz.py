from datetime import timedelta
from uuid import uuid4

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from .auditoria import registrar
from .contas import painel_required
from .leitores import exigencia, leitor_atual
from .limites import consumir
from .models import Categoria, Leitor, OpcaoQuiz, PerguntaQuiz, Publicacao, RespostaQuiz, SessaoQuiz, Tag
from .rede import ip_da_requisicao
from .siteconfig import pagina_funcional
from .permissoes import GRUPO_AUTOR, GRUPO_REVISOR, tem_papel
from .paginacao import pagina_de

Estado = PerguntaQuiz.Estado
CHAVE_NAVEGADOR = "ownpaper_quiz_navegador"
RETENCAO_VISITANTE = timedelta(days=1)


class QuestaoForm(forms.ModelForm):
    class Meta:
        model = PerguntaQuiz
        fields = ["enunciado", "explicacao", "categoria", "tags", "exigir_todas_corretas"]
        labels = {"enunciado": "Pergunta", "explicacao": "Explicação", "exigir_todas_corretas": "Exigir todas as alternativas corretas"}
        help_texts = {"exigir_todas_corretas": "Para questões com várias corretas, desmarque para aceitar qualquer subconjunto correto."}
        widgets = {"explicacao": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["categoria"].queryset = Categoria.objects.filter(situacao=Categoria.Situacao.APROVADA)
        self.fields["tags"].queryset = Tag.objects.filter(situacao=Tag.Situacao.APROVADA)


class EdicaoQuestaoForm(QuestaoForm):
    revisao = forms.CharField(widget=forms.HiddenInput)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["revisao"] = self.instance.atualizada_em.isoformat()

    def clean(self):
        dados = super().clean()
        if dados.get("revisao") != self.initial["revisao"]:
            raise ValidationError("A pergunta mudou desde que você abriu a edição. Volte à pergunta e abra a edição novamente.")
        return dados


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
    categoria = forms.ModelChoiceField(label="Categoria", queryset=Categoria.objects.none(), required=False,
                                       empty_label="Todas")
    tag = forms.ModelChoiceField(label="Tag", queryset=Tag.objects.none(), required=False, empty_label="Todas")
    quantidade = forms.TypedChoiceField(choices=[(5, "5"), (10, "10"), (20, "20")], coerce=int, initial=10)

    def __init__(self, *args, quantidade_padrao=10, **kwargs):
        super().__init__(*args, **kwargs)
        campo = self.fields["quantidade"]
        campo.choices = [(numero, str(numero)) for numero in sorted({5, 10, 20, quantidade_padrao})]
        campo.initial = quantidade_padrao
        perguntas = _disponiveis().order_by()
        self.fields["categoria"].queryset = Categoria.objects.filter(
            pk__in=perguntas.values("categoria"), situacao=Categoria.Situacao.APROVADA,
        )
        self.fields["tag"].queryset = Tag.objects.filter(
            pk__in=perguntas.values("tags"), situacao=Tag.Situacao.APROVADA,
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


def _salvar_opcoes(pergunta, opcoes):
    linhas = [dados for dados in opcoes.cleaned_data if dados and not dados.get("DELETE")]
    OpcaoQuiz.objects.bulk_create([
        OpcaoQuiz(pergunta=pergunta, texto=dados["texto"], correta=dados["correta"], ordem=ordem)
        for ordem, dados in enumerate(linhas)
    ])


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
    _salvar_opcoes(pergunta, opcoes)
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


@painel_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def pergunta_editar(request, pk):
    _, revisor = _permissoes(request.user)
    if not revisor:
        raise PermissionDenied
    post = request.method == "POST"
    perguntas = PerguntaQuiz.objects.select_for_update() if post else PerguntaQuiz.objects.all()
    pergunta = get_object_or_404(perguntas, pk=pk, estado=Estado.APROVADA)
    if not request.user.is_superuser and pergunta.criada_por_id == request.user.pk:
        raise PermissionDenied

    dados = request.POST if post else None
    form = EdicaoQuestaoForm(dados, instance=pergunta)
    opcoes = OpcoesFormSet(dados, prefix="opcoes", initial=list(pergunta.opcoes.values("texto", "correta")))
    if post and form.is_valid() and opcoes.is_valid():
        pergunta = form.save()
        pergunta.opcoes.all().delete()
        _salvar_opcoes(pergunta, opcoes)
        registrar("quiz_pergunta_editada", usuario=request.user, alvo=pergunta)
        messages.success(request, "Pergunta atualizada.")
        return redirect("editorial:quiz_pergunta", pk=pergunta.pk)
    return render(request, "editorial/quiz_pergunta_nova.html", {"form": form, "opcoes": opcoes, "pergunta": pergunta})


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
        "pode_editar": pode_decidir and pergunta.estado == Estado.APROVADA,
    })


def _disponiveis():
    return PerguntaQuiz.objects.filter(ativa=True, estado=Estado.APROVADA)


def _quiz_habilitado():
    if not settings.OWNPAPER_QUIZ_ATIVO:
        raise Http404


def _criar_sessao(request, titulo, perguntas, leitor, publicacao=None):
    selecionadas = list(perguntas.values_list("pk", flat=True))
    # Leia enunciado e alternativas juntos para que uma edição concorrente não misture versões.
    linhas = _disponiveis().filter(pk__in=selecionadas).order_by("opcoes__ordem", "opcoes__pk").values_list(
        "pk", "enunciado", "explicacao", "exigir_todas_corretas", "opcoes__texto", "opcoes__correta",
    )
    instantaneos = {}
    for pk, enunciado, explicacao, todas, texto, correta in linhas:
        questao = instantaneos.setdefault(pk, {
            "id": pk, "enunciado": enunciado, "explicacao": explicacao, "todas": todas, "opcoes": [],
        })
        if texto is not None:
            questao["opcoes"].append({"texto": texto, "correta": correta})
    questoes = [instantaneos[pk] for pk in selecionadas if pk in instantaneos]
    return _sessao_com_questoes(request, titulo, questoes, leitor, publicacao=publicacao)


def _sessao_com_questoes(request, titulo, questoes, leitor, publicacao=None):
    if not questoes:
        return None
    navegador = None
    if leitor is None:
        navegador = request.session.get(CHAVE_NAVEGADOR) or str(uuid4())
        request.session[CHAVE_NAVEGADOR] = navegador
    return SessaoQuiz.objects.create(
        publicacao=publicacao, leitor=leitor, navegador=navegador, titulo=titulo, questoes=questoes,
    )


def _pode_iniciar(request, leitor):
    ip = ip_da_requisicao(request)
    return consumir("quiz", ip, leitor.email if leitor else ip, limite_ip=60, limite_email=20 if leitor else 60)


def _url_sessao(pk, na_publicacao):
    caminho = reverse("editorial:quiz_sessao", args=[pk])
    return caminho + ("?na_publicacao=1" if na_publicacao else "")


@never_cache
@require_http_methods(["GET", "POST"])
def estudo(request):
    _quiz_habilitado()
    leitor = leitor_atual(request)
    if request.method == "POST" and leitor is None and settings.OWNPAPER_QUIZ_REQUER_LOGIN:
        return exigencia(request)
    pagina = pagina_funcional(request, "quiz")
    form = EstudoForm(request.POST or None, quantidade_padrao=pagina.get("itens_por_sessao", 10))
    perguntas = _disponiveis()
    if request.method == "POST" and form.is_valid():
        if not _pode_iniciar(request, leitor):
            form.add_error(None, "Aguarde alguns minutos antes de iniciar outro quiz.")
            return render(request, "editorial/quiz_iniciar.html", {
                "form": form, "titulo": "Quiz", "pagina_funcional": pagina, "leitor": leitor,
            }, status=429)
        categoria = form.cleaned_data["categoria"]
        if categoria:
            perguntas = perguntas.filter(categoria=categoria)
        tag = form.cleaned_data["tag"]
        if tag:
            perguntas = perguntas.filter(tags=tag)
        sessao = _criar_sessao(request, "Quiz de estudo", perguntas.order_by("?")[:form.cleaned_data["quantidade"]], leitor)
        if sessao:
            return redirect("editorial:quiz_sessao", pk=sessao.pk)
        form.add_error(None, "Ainda não há perguntas disponíveis para esta seleção.")
    return render(request, "editorial/quiz_iniciar.html", {
        "form": form, "titulo": "Quiz", "pagina_funcional": pagina, "sem_perguntas": not perguntas.exists(),
        "leitor": leitor,
    })


@never_cache
@require_http_methods(["GET", "POST"])
def iniciar_publicacao(request, slug):
    _quiz_habilitado()
    leitor = leitor_atual(request)
    publicacao = get_object_or_404(
        Publicacao.objects.filter(versao_publica__quiz_habilitado=True).select_related("versao_publica"),
        slug=slug,
    )
    na_publicacao = request.GET.get("na_publicacao") == "1"
    if request.method == "POST" and leitor is None and settings.OWNPAPER_QUIZ_REQUER_LOGIN:
        return exigencia(request, destino=publicacao.get_absolute_url() + "#quiz-publicacao" if na_publicacao else None)
    versao = publicacao.versao_publica
    titulo = f"Quiz · {versao.titulo}"[:255]
    if request.method == "POST":
        if not _pode_iniciar(request, leitor):
            messages.error(request, "Aguarde alguns minutos antes de iniciar outro quiz.")
            return redirect(publicacao.get_absolute_url() + "#quiz-publicacao")
        perguntas = _disponiveis().filter(pk__in=versao.perguntas.values("pk"))[:100]
        sessao = _criar_sessao(request, titulo, perguntas, leitor, publicacao=publicacao)
        if sessao:
            return redirect(_url_sessao(sessao.pk, na_publicacao))
        if na_publicacao:
            return render(request, "editorial/quiz_etapa.html", {"sem_perguntas": True})
        messages.error(request, "Ainda não há perguntas disponíveis para esta publicação.")
    return render(request, "editorial/quiz_iniciar.html", {"titulo": titulo, "artigo": publicacao, "leitor": leitor})


def _minhas_sessoes(request, leitor):
    condicao = Q(leitor=leitor) if leitor else Q(pk__in=[])
    navegador = request.session.get(CHAVE_NAVEGADOR)
    if navegador and not settings.OWNPAPER_QUIZ_REQUER_LOGIN:
        condicao |= Q(leitor__isnull=True, navegador=navegador, criada_em__gte=timezone.now() - RETENCAO_VISITANTE)
    return SessaoQuiz.objects.filter(condicao)


def _indices_corretos(pergunta):
    return {indice for indice, opcao in enumerate(pergunta["opcoes"]) if opcao["correta"]}


def _atualizar_sessao(sessao, escolha, acao):
    total = len(sessao.questoes)
    if acao != "finalizar" and sessao.proxima >= total:
        return
    if acao in {"responder", "pular"}:
        pergunta = sessao.questoes[sessao.proxima]
        marcadas = set(escolha)
        validas = set(range(len(pergunta["opcoes"])))
        corretas = _indices_corretos(pergunta)
        if acao == "responder":
            if len(corretas) == 1 and (len(escolha) != 1 or not marcadas <= validas):
                raise ValidationError("Selecione apenas uma alternativa.")
            if not marcadas or not marcadas <= validas:
                raise ValidationError("Selecione uma ou mais alternativas.")
        acertou = marcadas == corretas if pergunta["todas"] else bool(marcadas and marcadas <= corretas)
        RespostaQuiz.objects.create(
            sessao=sessao, indice=sessao.proxima, marcadas=sorted(marcadas) if acao == "responder" else [],
            correta=acertou if acao == "responder" else None,
            pergunta_id=PerguntaQuiz.objects.filter(pk=pergunta.get("id")).values_list("pk", flat=True).first(),
        )
        sessao.proxima += 1
    if acao == "finalizar" or sessao.proxima == total:
        sessao.finalizada_em = timezone.now()
    sessao.save(update_fields=["proxima", "finalizada_em"])


@never_cache
@require_http_methods(["GET", "POST"])
def sessao(request, pk):
    _quiz_habilitado()
    leitor = leitor_atual(request)
    queryset = _minhas_sessoes(request, leitor)
    na_publicacao = request.GET.get("na_publicacao") == "1"
    if request.method == "POST":
        acao = request.POST.get("acao")
        if acao not in {"responder", "pular", "finalizar", "refazer", "salvar"}:
            raise PermissionDenied
        try:
            with transaction.atomic():
                item = get_object_or_404(queryset.select_for_update(), pk=pk)
                if acao == "salvar":
                    if not leitor or not item.finalizada_em or item.leitor_id not in (None, leitor.pk):
                        raise PermissionDenied
                    if item.leitor_id is None:
                        item.leitor = leitor
                        item.navegador = None
                        item.save(update_fields=["leitor", "navegador"])
                    return redirect("editorial:quiz_historico")
                if acao == "refazer" and item.finalizada_em and _pode_iniciar(request, leitor):
                    erros = item.respostas.exclude(correta=True).values_list("indice", flat=True)
                    nova = _sessao_com_questoes(request, item.titulo, [item.questoes[i] for i in erros],
                                               item.leitor, item.publicacao)
                    if nova:
                        return redirect(_url_sessao(nova.pk, na_publicacao and bool(item.publicacao_id)))
                elif acao != "refazer" and not item.finalizada_em and request.POST.get("indice") == str(item.proxima):
                    escolha = [int(valor) for valor in request.POST.getlist("escolha") if valor.isascii() and valor.isdigit() and len(valor) <= 3]
                    _atualizar_sessao(item, escolha, acao)
        except ValidationError as erro:
            messages.error(request, erro.messages[0])
        return redirect(_url_sessao(pk, na_publicacao and bool(item.publicacao_id)))

    item = get_object_or_404(queryset, pk=pk)
    na_publicacao = na_publicacao and bool(item.publicacao_id)
    total = len(item.questoes)
    feedback = None
    if item.finalizada_em:
        respostas = {resposta.indice: resposta for resposta in item.respostas.all()}
        acertos = sum(resposta.correta is True for resposta in respostas.values())
        erros = sum(resposta.correta is False for resposta in respostas.values())
        dados = {"acertos": acertos, "erros": erros, "pulos": len(respostas) - acertos - erros,
                 "percentual": round(100 * acertos / len(respostas), 2) if respostas else 0}
        revisao = [(item.questoes[indice], resposta) for indice, resposta in respostas.items()]
    else:
        dados = revisao = None
        if item.proxima:
            anterior = item.respostas.filter(indice=item.proxima - 1, correta__isnull=False).first()
            if anterior:
                feedback = {"correta": anterior.correta, "explicacao": item.questoes[anterior.indice]["explicacao"]}
    pergunta = None if dados else item.questoes[item.proxima]
    return render(request, "editorial/quiz_etapa.html" if na_publicacao else "editorial/quiz_sessao.html", {
        "sessao": item,
        "pergunta": pergunta,
        "selecao_unica": pergunta is not None and len(_indices_corretos(pergunta)) == 1,
        "total": total,
        "resultado": dados,
        "revisao": revisao,
        "feedback": feedback,
        "na_publicacao": na_publicacao,
        "url_etapa": _url_sessao(pk, na_publicacao),
        "url_resultado": _url_sessao(pk, False),
        "leitor": leitor,
    })


@never_cache
@require_safe
def historico(request):
    _quiz_habilitado()
    leitor = leitor_atual(request)
    if not leitor:
        return exigencia(request)
    competidores = Leitor.objects.filter(ativo=True, sessaoquiz__finalizada_em__isnull=False).annotate(
        pontos=Count("sessaoquiz__respostas__pergunta", distinct=True, filter=Q(sessaoquiz__respostas__correta=True)),
    )
    pontos = competidores.filter(pk=leitor.pk).values_list("pontos", flat=True).first() or 0
    posicao = 1 + competidores.filter(pontos__gt=pontos).count() if pontos else None
    sessoes = SessaoQuiz.objects.filter(leitor=leitor, finalizada_em__isnull=False).annotate(
        acertos=Count("respostas", filter=Q(respostas__correta=True)),
    ).order_by("-finalizada_em", "pk")
    return render(request, "editorial/quiz_historico.html", {
        "leitor": leitor, "pagina": pagina_de(request, sessoes), "pontos": pontos, "posicao": posicao,
    })


def limpar_sessoes_visitante():
    return SessaoQuiz.objects.filter(
        leitor__isnull=True, navegador__isnull=False, criada_em__lt=timezone.now() - RETENCAO_VISITANTE,
    ).delete()[0]
