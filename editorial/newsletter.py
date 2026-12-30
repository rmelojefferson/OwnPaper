from datetime import timedelta
from uuid import uuid4

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, OuterRef, Q, Subquery
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html, strip_tags
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from .auditoria import registrar
from .contas import painel_required
from . import turnstile
from .html import sanitizar_html
from .limites import consumir
from .models import CampanhaNewsletter, EmailFila, EventoNewsletter, InscritoNewsletter
from .rede import ip_da_requisicao
from .paginacao import pagina_de
from .siteconfig import nome_site, pagina_funcional
from .widgets import EditorTexto

SAL = "ownpaper.newsletter"
SAL_CAMPANHA = "ownpaper.newsletter.campanha"
CONSENTIMENTO_VERSAO = "inscricao_consentimento_v1"


class SolicitarForm(forms.Form):
    email = forms.EmailField(label="E-mail", max_length=254)


class InscreverForm(SolicitarForm):
    consentimento = forms.BooleanField(label="Quero receber a newsletter por e-mail.")


class CampanhaForm(forms.ModelForm):
    idempotencia = forms.UUIDField(widget=forms.HiddenInput, initial=uuid4)
    origem = forms.ChoiceField(label="Destinatários", required=False)

    class Meta:
        model = CampanhaNewsletter
        fields = ["titulo", "assunto", "origem", "corpo"]
        labels = {"titulo": "Nome interno da campanha"}
        widgets = {"corpo": EditorTexto("Mensagem", rows=12)}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        origens = InscritoNewsletter.objects.exclude(origem="").order_by("origem").values_list("origem", flat=True).distinct()
        self.fields["origem"].choices = [("", "Todas as inscrições ativas"), *[(origem, origem) for origem in origens]]

    def clean_assunto(self):
        assunto = self.cleaned_data["assunto"]
        if "\r" in assunto or "\n" in assunto:
            raise forms.ValidationError("Use apenas uma linha no assunto.")
        return assunto

    def clean_corpo(self):
        corpo = sanitizar_html(self.cleaned_data["corpo"])
        if not strip_tags(corpo).strip():
            raise forms.ValidationError("Escreva a mensagem da campanha.")
        return corpo


def _link(inscrito, acao):
    token = signing.dumps({"pk": inscrito.pk, "rev": str(inscrito.revisao), "acao": acao}, salt=SAL)
    caminho = reverse("editorial:newsletter_confirmar", args=[acao, token])
    return settings.PUBLIC_BASE_URL + caminho


def _inscrever(email):
    inscrito, _ = InscritoNewsletter.objects.select_for_update().get_or_create(email=email, defaults={"origem": "site"})
    if inscrito.ativo and inscrito.consentimento:
        return
    inscrito.ativo = inscrito.consentimento = True
    inscrito.confirmado_em = timezone.now()
    inscrito.revisao = uuid4()
    inscrito.save(update_fields=["ativo", "consentimento", "confirmado_em", "revisao", "atualizado_em"])
    EventoNewsletter.objects.create(inscrito=inscrito, tipo=CONSENTIMENTO_VERSAO)


def _cancelar(email):
    inscrito = InscritoNewsletter.objects.filter(email=email, ativo=True, consentimento=True).first()
    if inscrito is not None:
        link = _link(inscrito, "cancelar")
        EmailFila.objects.create(
            destinatario=email,
            assunto=f"Cancelar a newsletter de {nome_site()}",
            texto=f"Abra este link para cancelar sua inscrição.\n\n{link}",
            expira_em=timezone.now() + timedelta(days=365),
        )
        EventoNewsletter.objects.create(inscrito=inscrito, tipo="cancelamento_solicitado")


@transaction.atomic
def _solicitar(request, acao, email):
    email = email.casefold()
    if not consumir("newsletter", ip_da_requisicao(request), email):
        return False
    if acao == "inscrever":
        _inscrever(email)
    else:
        _cancelar(email)
    return True


@require_http_methods(["GET", "POST"])
def publica(request):
    if not settings.OWNPAPER_NEWSLETTER_ATIVA:
        raise Http404
    acao = request.POST.get("acao")
    formas = {
        "inscrever": InscreverForm(request.POST if acao == "inscrever" else None, prefix="inscrever"),
        "cancelar": SolicitarForm(request.POST if acao == "cancelar" else None, prefix="cancelar"),
    }
    if acao in formas and formas[acao].is_valid() and turnstile.verificar(formas[acao], request, "newsletter_" + acao):
        if not _solicitar(request, acao, formas[acao].cleaned_data["email"]):
            messages.warning(request, "Limite de solicitações atingido. Tente novamente em alguns minutos.")
        elif acao == "inscrever":
            messages.success(request, "Inscrição ativa. Você pode cancelar a qualquer momento pelo link nas edições.")
        else:
            messages.success(request, "Se o endereço estiver inscrito, você receberá um link de cancelamento por e-mail.")
        return redirect("editorial:newsletter")
    return render(request, "editorial/newsletter.html", {
        "formas": formas, "titulo": "Newsletter", "pagina_funcional": pagina_funcional(request, "newsletter"),
    })


def _validar_token(acao, token):
    if acao not in {"inscrever", "cancelar"}:
        return None
    horas = 24 if acao == "inscrever" else 24 * 365
    try:
        dados = signing.loads(token, salt=SAL, max_age=timedelta(hours=horas))
    except signing.BadSignature:
        return None
    if dados.get("acao") != acao:
        return None
    dados["ativo"] = acao == "cancelar"
    return dados


@transaction.atomic
def _confirmar(dados):
    inscrito = InscritoNewsletter.objects.select_for_update().filter(
        pk=dados["pk"], revisao=dados["rev"], ativo=dados["ativo"],
    ).first()
    if inscrito is None:
        return False
    inscrito.ativo = not dados["ativo"]
    inscrito.consentimento = inscrito.ativo
    inscrito.confirmado_em = timezone.now() if inscrito.ativo else None
    inscrito.revisao = uuid4()
    inscrito.save(update_fields=["ativo", "consentimento", "confirmado_em", "revisao", "atualizado_em"])
    tipo = "inscricao_confirmada" if inscrito.ativo else "cancelamento_confirmado"
    EventoNewsletter.objects.create(inscrito=inscrito, tipo=tipo)
    return True


@never_cache
@require_http_methods(["GET", "POST"])
def confirmar(request, acao, token):
    dados = _validar_token(acao, token)
    valido = bool(dados and InscritoNewsletter.objects.filter(
        pk=dados["pk"], revisao=dados["rev"], ativo=dados["ativo"],
    ).exists())
    if request.method == "POST" and valido and _confirmar(dados):
        texto = pagina_funcional(request, "newsletter").get("mensagem_sucesso") if acao == "inscrever" else None
        messages.success(request, texto or ("Inscrição confirmada." if acao == "inscrever" else "Inscrição cancelada."))
        resposta = redirect("editorial:newsletter")
    else:
        resposta = render(request, "editorial/newsletter_confirmar.html", {"valido": valido, "acao": acao})
    resposta.headers["Referrer-Policy"] = "no-referrer"
    return resposta


def _checar_admin(user):
    if not user.is_superuser:
        raise PermissionDenied


@painel_required
@require_safe
def painel(request):
    _checar_admin(request.user)
    termo = request.GET.get("q", "").strip()[:150]
    ultimo_evento = EventoNewsletter.objects.filter(
        inscrito_id=OuterRef("pk"),
        tipo__in=("inscricao_solicitada", "cancelamento_confirmado"),
    ).order_by("-pk").values("tipo")[:1]
    inscritos = InscritoNewsletter.objects.annotate(ultimo_evento=Subquery(ultimo_evento))
    if termo:
        inscritos = inscritos.filter(email__icontains=termo)
    return render(request, "editorial/newsletter_painel.html", {
        "pagina": pagina_de(request, inscritos),
        "termo": termo,
        "campanhas": CampanhaNewsletter.objects.annotate(
            total=Count("envios"),
            enviados=Count("envios", filter=Q(envios__estado=EmailFila.Estado.ENVIADO)),
        ).order_by("-pk")[:10],
    })


def _elegiveis(origem):
    inscritos = InscritoNewsletter.objects.filter(ativo=True, consentimento=True)
    return inscritos.filter(origem=origem) if origem else inscritos


@transaction.atomic
def _enfileirar(form, usuario):
    rascunho = form.save(commit=False)
    campanha, nova = CampanhaNewsletter.objects.get_or_create(
        chave=form.cleaned_data["idempotencia"],
        defaults={
            "titulo": rascunho.titulo, "assunto": rascunho.assunto, "origem": rascunho.origem,
            "corpo": rascunho.corpo, "responsavel": usuario,
        },
    )
    if not nova:
        if campanha.responsavel_id != usuario.pk:
            raise PermissionDenied
        return campanha
    total = 0
    lote = []
    for inscrito in _elegiveis(campanha.origem).iterator(chunk_size=500):
        link = _link(inscrito, "cancelar")
        html = campanha.corpo + str(format_html('<p><a href="{}">Cancelar inscrição</a></p>', link))
        lote.append(EmailFila(
            campanha=campanha, inscrito=inscrito, destinatario=inscrito.email, assunto=campanha.assunto,
            texto=f"{strip_tags(campanha.corpo)}\n\nCancelar inscrição\n{link}", html=html,
        ))
        if len(lote) == 500:
            EmailFila.objects.bulk_create(lote)
            total += len(lote)
            lote.clear()
    if lote:
        EmailFila.objects.bulk_create(lote)
        total += len(lote)
    registrar("newsletter_campanha_enfileirada", usuario=usuario, alvo=campanha, detalhes=str(total))
    return campanha


@painel_required
@require_http_methods(["GET", "POST"])
def campanha_nova(request):
    _checar_admin(request.user)
    if request.method == "GET":
        return render(request, "editorial/newsletter_campanha_nova.html", {"form": CampanhaForm()})
    if "revisao" in request.POST:
        try:
            revisao = signing.loads(request.POST["revisao"], max_age=timedelta(minutes=30), salt=SAL_CAMPANHA)
            if revisao["usuario"] != request.user.pk:
                raise signing.BadSignature
        except signing.BadSignature:
            messages.error(request, "A revisão expirou. Preencha a campanha para revisá-la novamente.")
            return redirect("editorial:newsletter_campanha_nova")
        if request.POST.get("acao") == "editar":
            return render(request, "editorial/newsletter_campanha_nova.html", {
                "form": CampanhaForm(initial=revisao["campos"]),
            })
        form = CampanhaForm(revisao["campos"])
        if request.POST.get("acao") == "enfileirar" and form.is_valid():
            campanha = _enfileirar(form, request.user)
            if campanha.envios.exists():
                messages.success(request, "Campanha registrada na fila de envio.")
            else:
                messages.warning(request, "A campanha ficou sem destinatários elegíveis no momento da confirmação.")
            return redirect("editorial:newsletter_campanha", pk=campanha.pk)
    else:
        form = CampanhaForm(request.POST)
        if form.is_valid():
            campos = {**form.cleaned_data, "idempotencia": str(form.cleaned_data["idempotencia"])}
            total = _elegiveis(campos["origem"]).count()
            return render(request, "editorial/newsletter_campanha_nova.html", {
                "campanha": campos,
                "total": total,
                "revisao": signing.dumps({"usuario": request.user.pk, "campos": campos}, salt=SAL_CAMPANHA, compress=True),
            })
    return render(request, "editorial/newsletter_campanha_nova.html", {"form": form})


@painel_required
@require_safe
def campanha_detalhe(request, pk):
    _checar_admin(request.user)
    campanha = get_object_or_404(CampanhaNewsletter, pk=pk)
    contagem = campanha.envios.aggregate(**{
        estado: Count("pk", filter=Q(estado=estado)) for estado in EmailFila.Estado.values
    })
    return render(request, "editorial/newsletter_campanha.html", {
        "campanha": campanha, "contagem": contagem, "pagina": pagina_de(request, campanha.envios.all()),
    })
