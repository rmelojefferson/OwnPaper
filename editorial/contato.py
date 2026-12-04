from uuid import uuid4

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.html import format_html, strip_tags
from django.views.decorators.http import require_http_methods, require_safe

from .auditoria import registrar
from . import turnstile
from .contas import painel_required
from .html import sanitizar_html
from .limites import consumir
from .models import EmailFila, InteracaoContato, MensagemContato, PerfilPainel
from .permissoes import GRUPO_OPERADOR, tem_papel
from .rede import ip_da_requisicao
from .paginacao import pagina_de
from .widgets import EditorTexto

Status = MensagemContato.Status
Tipo = InteracaoContato.Tipo
from .siteconfig import nome_site, pagina_funcional


class ContatoForm(forms.Form):
    nome = forms.CharField(label="Nome", max_length=120)
    email = forms.EmailField(label="E-mail", max_length=254)
    assunto = forms.CharField(label="Assunto", max_length=250, required=False)
    mensagem = forms.CharField(label="Mensagem", max_length=5000, widget=forms.Textarea(attrs={"rows": 7}))
    sitio = forms.CharField(label="Site", required=False, widget=forms.HiddenInput)
    consentimento = forms.BooleanField(label="Autorizo o uso destes dados para responder ao contato.")


class AcaoForm(forms.Form):
    idempotencia = forms.UUIDField(widget=forms.HiddenInput, initial=uuid4)


class AtribuirForm(AcaoForm):
    responsavel = forms.ModelChoiceField(label="Responsável", queryset=get_user_model().objects.none(), required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["responsavel"].queryset = get_user_model().objects.filter(
            Q(is_superuser=True) | Q(groups__name=GRUPO_OPERADOR), is_active=True, is_staff=True,
        ).distinct().order_by("username")


class StatusForm(AcaoForm):
    status = forms.ChoiceField(label="Situação", choices=Status.choices)


class EmailForm(AcaoForm):
    destinatario = forms.EmailField(label="Destinatário", max_length=254)
    assunto = forms.CharField(label="Assunto", max_length=255)
    corpo = forms.CharField(label="Mensagem", max_length=15000, widget=EditorTexto("Mensagem", rows=7))

    def __init__(self, *args, somente_origem=False, **kwargs):
        super().__init__(*args, **kwargs)
        if somente_origem:
            self.fields["destinatario"].disabled = True

    def clean_assunto(self):
        assunto = self.cleaned_data["assunto"]
        if "\n" in assunto or "\r" in assunto:
            raise forms.ValidationError("O assunto deve caber em uma linha.")
        return assunto

    def clean_corpo(self):
        corpo = sanitizar_html(self.cleaned_data["corpo"])
        if not strip_tags(corpo).strip():
            raise forms.ValidationError("Escreva o conteúdo da mensagem.")
        return corpo


@transaction.atomic
def _receber(form, ip, destinatario=""):
    dados = form.cleaned_data
    if dados["sitio"]:
        return True
    if not consumir("contato", ip, dados["email"]):
        return False
    mensagem = MensagemContato.objects.create(**{campo: dados[campo] for campo in ("nome", "email", "assunto", "mensagem")})
    if destinatario:
        EmailFila.objects.create(
            destinatario=destinatario, assunto="Nova mensagem de contato",
            texto=f"{mensagem.nome} <{mensagem.email}>\n{mensagem.assunto}\n\n{mensagem.mensagem}",
        )
    return True


@require_http_methods(["GET", "POST"])
def publica(request):
    if not settings.OWNPAPER_CONTATO_ATIVO:
        raise Http404
    form = ContatoForm(request.POST or None)
    pagina = pagina_funcional(request, "contato")
    codigo = 200
    if request.method == "POST" and form.is_valid() and turnstile.verificar(form, request, "contato"):
        if _receber(form, ip_da_requisicao(request), pagina.get("email_destino", "")):
            messages.success(request, pagina.get("mensagem_sucesso") or "Mensagem recebida.")
            return redirect("editorial:contato")
        form.add_error(None, "Você enviou várias mensagens. Aguarde alguns minutos para tentar novamente.")
        codigo = 429
    return render(request, "editorial/contato.html", {"form": form, "titulo": "Contato", "pagina_funcional": pagina}, status=codigo)


def _mensagens(usuario):
    if not tem_papel(usuario, GRUPO_OPERADOR):
        raise PermissionDenied
    queryset = MensagemContato.objects.all()
    return queryset if usuario.is_superuser else queryset.filter(responsavel=usuario)


@painel_required
@require_safe
def lista(request):
    caixa = _mensagens(request.user).select_related("responsavel")
    status = request.GET.get("status")
    termo = request.GET.get("q", "").strip()[:150]
    if status in Status.values:
        caixa = caixa.filter(status=status)
    if termo:
        caixa = caixa.filter(Q(nome__icontains=termo) | Q(email__icontains=termo) | Q(assunto__icontains=termo))
    return render(request, "editorial/contatos.html", {
        "pagina": pagina_de(request, caixa), "status": status, "estados": Status.choices, "termo": termo,
    })


def _criar_envio(tipo, dados, titular, mensagem):
    assinatura = titular.get_full_name() or titular.username
    corpo = dados["corpo"]
    anexo = ""
    if tipo == Tipo.ENCAMINHAMENTO:
        anexo = f"\n\nMensagem original de {mensagem.nome} <{mensagem.email}>\n\n{mensagem.mensagem}"
    corpo_html = corpo + str(format_html("<p>{}<br>{}</p>", assinatura, nome_site()))
    if anexo:
        corpo_html += str(format_html("<blockquote>{}</blockquote>", anexo.strip()))
    texto = f"{strip_tags(corpo)}\n\n{assinatura}\n{nome_site()}{anexo}"
    copia = ""
    if tipo == Tipo.RESPOSTA:
        copia = PerfilPainel.objects.filter(usuario=titular).values_list(
            "email_monitoramento_respostas", flat=True,
        ).first() or ""
    return EmailFila.objects.create(
        destinatario=dados["destinatario"],
        assunto=dados["assunto"],
        texto=texto,
        html=corpo_html,
        copia=copia,
    )


@transaction.atomic
def _executar(pk, usuario, acao, dados):
    mensagem = get_object_or_404(_mensagens(usuario).select_for_update(), pk=pk)
    chave = dados["idempotencia"]
    if InteracaoContato.objects.filter(idempotencia=chave, mensagem=mensagem, usuario=usuario).exists():
        return
    envio = None
    if acao == Tipo.ATRIBUICAO:
        if not usuario.is_superuser:
            raise PermissionDenied
        mensagem.responsavel = dados["responsavel"]
        mensagem.save(update_fields=["responsavel", "atualizada_em"])
        detalhes = mensagem.responsavel.username if mensagem.responsavel else "Sem responsável"
    elif acao == Tipo.STATUS:
        mensagem.status = dados["status"]
        mensagem.save(update_fields=["status", "atualizada_em"])
        detalhes = mensagem.get_status_display()
    else:
        envio = _criar_envio(acao, dados, usuario, mensagem)
        detalhes = envio.assunto
    InteracaoContato.objects.create(
        mensagem=mensagem, tipo=acao, usuario=usuario, idempotencia=chave, envio=envio, detalhes=detalhes,
    )
    registrar(f"contato_{acao}", usuario=usuario, alvo=mensagem)


@painel_required
@require_http_methods(["GET", "POST"])
def detalhe(request, pk):
    mensagem = get_object_or_404(_mensagens(request.user).select_related("responsavel"), pk=pk)
    acao = request.POST.get("acao")
    definicoes = [
        (Tipo.STATUS, StatusForm, {"status": mensagem.status}, {}),
        (Tipo.RESPOSTA, EmailForm, {"destinatario": mensagem.email, "assunto": f"Re: {mensagem.assunto or 'Contato'}"}, {"somente_origem": True}),
        (Tipo.ENCAMINHAMENTO, EmailForm, {"assunto": f"Enc: {mensagem.assunto or 'Contato'}"}, {}),
    ]
    if request.user.is_superuser:
        definicoes.insert(0, (Tipo.ATRIBUICAO, AtribuirForm, {"responsavel": mensagem.responsavel}, {}))
    if request.method == "POST" and acao not in [item[0] for item in definicoes]:
        raise PermissionDenied

    formularios = []
    for tipo, classe, initial, kwargs in definicoes:
        form = classe(request.POST if acao == tipo else None, initial=initial, **kwargs, prefix=tipo)
        if request.method == "POST" and acao == tipo and form.is_valid():
            _executar(pk, request.user, acao, form.cleaned_data)
            messages.success(request, "Operação registrada.")
            return redirect("editorial:contato_detalhe", pk=pk)
        formularios.append((tipo, tipo.label, form))
    return render(request, "editorial/contato_detalhe.html", {
        "mensagem": mensagem,
        "formularios": formularios,
        "interacoes": mensagem.interacoes.select_related("usuario", "envio")[:50],
    })
