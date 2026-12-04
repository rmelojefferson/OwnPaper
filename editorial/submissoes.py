import re

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape
from django.utils.text import normalize_newlines, slugify
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from .auditoria import registrar
from .contas import painel_required
from . import turnstile
from .html import sanitizar_html
from .leitores import exigencia, leitor_atual
from .limites import consumir
from .midias import _responder_arquivo, _storage, receber
from .models import Autor, Coautoria, EmailFila, Publicacao, Submissao, VersaoPublicacao
from .permissoes import GRUPO_REVISOR, tem_papel
from .rede import ip_da_requisicao
from .paginacao import pagina_de

Estado = Submissao.Estado
TRANSICOES = {
    Estado.RECEBIDA: (Estado.TRIAGEM, Estado.AJUSTES, Estado.ACEITA, Estado.REJEITADA),
    Estado.TRIAGEM: (Estado.AJUSTES, Estado.ACEITA, Estado.REJEITADA),
    Estado.AJUSTES: (Estado.ACEITA, Estado.REJEITADA),
    Estado.ACEITA: (Estado.AJUSTES, Estado.REJEITADA),
}


class EnvioForm(forms.ModelForm):
    orcid = forms.CharField(label="ORCID", required=False, max_length=60)
    arquivo = forms.FileField(label="Arquivo PDF", widget=forms.ClearableFileInput(attrs={"accept": "application/pdf,.pdf"}))
    consentimento = forms.BooleanField(label="Autorizo o uso destes dados para avaliação da proposta.")

    class Meta:
        model = Submissao
        fields = ["titulo", "resumo", "mensagem", "orcid"]
        widgets = {"resumo": forms.Textarea(attrs={"rows": 4}), "mensagem": forms.Textarea(attrs={"rows": 4})}

    def clean_orcid(self):
        texto = self.cleaned_data["orcid"].strip()
        if not texto:
            if settings.OWNPAPER_SUBMISSOES_ORCID_OBRIGATORIO:
                raise ValidationError("Informe seu ORCID.")
            return ""
        bruto = re.sub(r"^https?://orcid\.org/", "", texto, flags=re.I).replace("-", "").upper()
        if not re.fullmatch(r"[0-9]{15}[0-9X]", bruto):
            raise ValidationError("Informe um ORCID válido.")
        acumulado = 0
        for digito in bruto[:15]:
            acumulado = (acumulado + int(digito)) * 2
        esperado = (12 - acumulado % 11) % 11
        if bruto[-1] != ("X" if esperado == 10 else str(esperado)):
            raise ValidationError("Informe um ORCID válido.")
        return "-".join(bruto[i:i + 4] for i in range(0, 16, 4))


class ComplementoForm(forms.ModelForm):
    texto_final = forms.CharField(label="Texto final", max_length=120000, widget=forms.Textarea(attrs={"rows": 12}))

    class Meta:
        model = Submissao
        fields = ["nome_publico", "mini_bio", "texto_final"]
        labels = {"nome_publico": "Nome de exibição", "mini_bio": "Mini bio"}
        widgets = {"mini_bio": forms.Textarea(attrs={"rows": 4})}


class DecisaoForm(forms.Form):
    estado = forms.ChoiceField(label="Decisão", choices=())
    observacao = forms.CharField(label="Observação", required=False, max_length=4000, widget=forms.Textarea(attrs={"rows": 4}))

    def __init__(self, *args, estados, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["estado"].choices = [(estado, estado.label) for estado in estados]


@transaction.atomic
def _registrar_envio(form, leitor, midia):
    submissao = form.save(commit=False)
    submissao.arquivo = midia
    submissao.leitor = leitor
    submissao.save()
    registrar("submissao_recebida", alvo=submissao)


@never_cache
@require_http_methods(["GET", "POST"])
def enviar(request):
    if not settings.OWNPAPER_SUBMISSOES_ATIVAS:
        raise Http404
    leitor = leitor_atual(request)
    if leitor is None:
        return exigencia(request)
    form = EnvioForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid() and turnstile.verificar(form, request, "submissao"):
        if not consumir("submissao", ip_da_requisicao(request), leitor.email, limite_ip=3, limite_email=2):
            form.add_error(None, "Aguarde antes de enviar outra proposta.")
        else:
            try:
                midia = receber(None, form.cleaned_data["arquivo"], form.cleaned_data["titulo"], "documento", confidencial=True)
            except ValidationError as erro:
                form.add_error("arquivo", erro)
            else:
                try:
                    _registrar_envio(form, leitor, midia)
                except BaseException:
                    midia.delete()
                    _storage().delete(midia.nome_arquivo)
                    raise
                messages.success(request, "Proposta recebida.")
                return redirect("editorial:submissao_enviar")
    return render(request, "editorial/submissao_enviar.html", {"form": form})


@never_cache
@require_http_methods(["GET", "POST"])
def complementar(request, token):
    leitor = leitor_atual(request)
    if leitor is None:
        return exigencia(request)
    submissao = get_object_or_404(Submissao, token=token, leitor=leitor, estado__in=[Estado.ACEITA, Estado.AJUSTES])
    form = ComplementoForm(request.POST or None, instance=submissao)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            atual = get_object_or_404(
                Submissao.objects.select_for_update(), pk=submissao.pk, estado__in=[Estado.ACEITA, Estado.AJUSTES],
            )
            for campo in form.Meta.fields:
                setattr(atual, campo, form.cleaned_data[campo])
            atual.save(update_fields=[*form.Meta.fields, "atualizada_em"])
            registrar("submissao_ficha_atualizada", alvo=atual)
        messages.success(request, "Ficha atualizada.")
        return redirect("editorial:home")
    return render(request, "editorial/submissao_complementar.html", {"submissao": submissao, "form": form})


def _revisor(user):
    if not tem_papel(user, GRUPO_REVISOR):
        raise PermissionDenied


@painel_required
@require_safe
def lista(request):
    _revisor(request.user)
    pendencias = Submissao.objects.select_related("leitor")
    estado = request.GET.get("estado")
    if estado in Estado.values:
        pendencias = pendencias.filter(estado=estado)
    return render(request, "editorial/submissoes.html", {
        "pagina": pagina_de(request, pendencias), "estados": Estado.choices, "estado": estado,
    })


@transaction.atomic
def _decidir(pk, user, estado, observacao):
    submissao = get_object_or_404(Submissao.objects.select_for_update(), pk=pk)
    if estado not in TRANSICOES.get(submissao.estado, ()):
        raise ValidationError("A proposta já recebeu uma decisão nesta etapa.")
    if estado in {Estado.AJUSTES, Estado.REJEITADA} and not observacao:
        raise ValidationError("Registre o motivo da decisão.")
    submissao.estado = estado
    submissao.observacao = observacao
    submissao.decidida_por = user
    submissao.save(update_fields=["estado", "observacao", "decidida_por", "atualizada_em"])
    if estado in {Estado.AJUSTES, Estado.ACEITA, Estado.REJEITADA}:
        corpo = f"Sua proposta \"{submissao.titulo}\" recebeu uma decisão. {submissao.get_estado_display()}.\n\n{observacao}"
        if estado != Estado.REJEITADA:
            caminho = reverse("editorial:submissao_complementar", args=[submissao.token])
            corpo += f"\n\nAbra o link para completar a ficha.\n{settings.PUBLIC_BASE_URL}{caminho}"
        EmailFila.objects.create(destinatario=submissao.leitor.email, assunto="Atualização da sua proposta", texto=corpo)
    registrar(f"submissao_{estado}", usuario=user, alvo=submissao)


def _paragrafos(texto):
    return "".join(f"<p>{escape(bloco)}</p>" for bloco in normalize_newlines(texto).split("\n\n") if bloco.strip())


@transaction.atomic
def _converter(pk, user):
    submissao = get_object_or_404(Submissao.objects.select_for_update(), pk=pk)
    if submissao.estado != Estado.ACEITA or not submissao.texto_final.strip():
        raise ValidationError("A proposta precisa estar aceita e ter o texto final.")
    autor, _ = Autor.objects.get_or_create(
        leitor=submissao.leitor,
        defaults={
            "slug": f"convidado-{submissao.leitor_id}",
            "nome_completo": submissao.leitor.nome,
            "nome_exibicao": submissao.nome_publico,
            "mini_bio": submissao.mini_bio,
            "orcid": submissao.orcid,
        },
    )
    base = slugify(submissao.titulo, allow_unicode=True)[:200] or "proposta"
    publicacao = Publicacao.objects.create(responsavel=user, slug=f"{base}-{submissao.token.hex[:12]}")
    versao = VersaoPublicacao.objects.create(
        publicacao=publicacao, criada_por=user, titulo=submissao.titulo, autor=autor,
        corpo=sanitizar_html(_paragrafos(submissao.texto_final)),
        resumo=sanitizar_html(_paragrafos(submissao.resumo)),
    )
    Coautoria.objects.create(
        versao=versao, autor=autor, estado=Coautoria.Estado.CONFIRMADA, decidida_em=timezone.now(),
    )
    publicacao.versao_atual = versao
    publicacao.save(update_fields=["versao_atual"])
    submissao.publicacao = publicacao
    submissao.estado = Estado.CONVERTIDA
    submissao.save(update_fields=["estado", "publicacao", "atualizada_em"])
    registrar("submissao_convertida", usuario=user, alvo=submissao)
    return publicacao


@painel_required
@require_http_methods(["GET", "POST"])
def detalhe(request, pk):
    _revisor(request.user)
    submissao = get_object_or_404(Submissao.objects.select_related("leitor", "arquivo"), pk=pk)
    estados = TRANSICOES.get(submissao.estado, ())
    decidir = request.method == "POST" and request.POST.get("acao") == "decidir"
    form = DecisaoForm(request.POST if decidir else None, estados=estados)
    pode_converter = request.user.is_superuser and submissao.estado == Estado.ACEITA and bool(submissao.texto_final.strip())
    if request.method == "POST":
        if decidir and form.is_valid():
            try:
                _decidir(pk, request.user, **form.cleaned_data)
            except ValidationError as erro:
                form.add_error(None, erro)
            else:
                messages.success(request, "Decisão registrada.")
                return redirect("editorial:submissao_detalhe", pk=pk)
        elif request.POST.get("acao") == "converter":
            if not pode_converter:
                raise PermissionDenied
            try:
                publicacao = _converter(pk, request.user)
            except ValidationError as erro:
                form.add_error(None, erro)
            else:
                messages.success(request, "Rascunho criado a partir da proposta.")
                return redirect("editorial:detalhe_painel", pk=publicacao.pk)
    return render(request, "editorial/submissao_detalhe.html", {
        "submissao": submissao, "form": form, "estados": estados, "pode_converter": pode_converter,
    })


@painel_required
@require_safe
def pdf(request, pk):
    _revisor(request.user)
    submissao = get_object_or_404(Submissao.objects.select_related("arquivo"), pk=pk)
    return _responder_arquivo(request, submissao.arquivo)
