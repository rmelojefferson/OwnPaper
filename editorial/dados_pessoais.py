from datetime import timedelta
from uuid import uuid4

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from .auditoria import registrar
from . import turnstile
from .contas import painel_required
from .limites import consumir
from .models import (
    AcessoLeitor, Autor, Avaliacao, Comentario, EmailFila, HistoricoQuiz, IdentidadeLeitor, InscritoNewsletter,
    Coautoria, CoautoriaSubmissao, Leitor, MensagemContato, PedidoPrivacidade, SessaoQuiz, Submissao,
)
from .paginacao import pagina_de
from .rede import ip_da_requisicao

SAL = "ownpaper.pedido-privacidade"
Tipo = PedidoPrivacidade.Tipo
Estado = PedidoPrivacidade.Estado


class PedidoForm(forms.Form):
    email = forms.EmailField(label="E-mail", max_length=254)
    tipo = forms.ChoiceField(choices=Tipo.choices, label="Solicitação")


def _link(pk, acao):
    token = signing.dumps({"pk": str(pk), "acao": acao}, salt=SAL)
    return settings.PUBLIC_BASE_URL + reverse("editorial:pedido_confirmar", args=[token])


@transaction.atomic
def _solicitar(request, email, tipo):
    if not consumir("privacidade", ip_da_requisicao(request), email):
        return
    pedido = PedidoPrivacidade.objects.create(email=email.casefold(), tipo=tipo)
    EmailFila.objects.create(
        destinatario=pedido.email,
        assunto="Confirme sua solicitação de privacidade",
        texto=f"Abra o link para confirmar sua solicitação.\n\n{_link(pedido.pk, 'confirmar')}",
        expira_em=pedido.criado_em + timedelta(hours=48),
    )


@never_cache
@require_http_methods(["GET", "POST"])
def solicitar(request):
    form = PedidoForm(request.POST or None)
    if request.method == "POST" and form.is_valid() and turnstile.verificar(form, request, "privacidade"):
        _solicitar(request, **form.cleaned_data)
        messages.success(request, "Confira seu e-mail para continuar com a solicitação.")
        return redirect("editorial:pedido_privacidade")
    return render(request, "editorial/pedido_privacidade.html", {"form": form})


def _dados(email):
    inscrito = InscritoNewsletter.objects.filter(email=email)
    leitores = Leitor.objects.filter(email=email)
    return {
        "email": email,
        "newsletter": list(inscrito.values("ativo", "consentimento", "origem", "confirmado_em", "criado_em")),
        "contatos": list(MensagemContato.objects.filter(email__iexact=email).values("assunto", "mensagem", "criada_em", "status")),
        "conta_publica": list(leitores.values(
            "nome", "nome_usuario", "orcid", "exibir_orcid", "orcid_busca_coautoria", "criado_em", "email_verificado_em",
        )),
        "comentarios": list(Comentario.objects.filter(autor__in=leitores).values("publicacao_id", "texto", "estado", "criado_em")),
        "avaliacoes": list(Avaliacao.objects.filter(autor__in=leitores).values("publicacao_id", "nota", "criada_em")),
        "identidades_externas": list(IdentidadeLeitor.objects.filter(leitor__in=leitores).values("provedor", "sujeito")),
        "quizzes": [
            {"titulo": sessao.titulo, "criada_em": sessao.criada_em, "finalizada_em": sessao.finalizada_em,
             "respostas": [{"pergunta": sessao.questoes[item.indice]["enunciado"],
                            "marcadas": item.marcadas, "correta": item.correta} for item in sessao.respostas.all()]}
            for sessao in SessaoQuiz.objects.filter(leitor__in=leitores).prefetch_related("respostas")
        ],
        "historico_quiz": [
            {**item, "dados": {chave: valor for chave, valor in item["dados"].items() if not chave.endswith("_id")}}
            for item in HistoricoQuiz.objects.filter(leitor__in=leitores).values("tipo", "publicacao_id", "registrado_em", "dados")
        ],
        "submissoes": list(Submissao.objects.filter(leitor__in=leitores).values(
            "titulo", "resumo", "mensagem", "orcid", "estado", "criada_em", "texto_final",
        )),
        "convites_coautoria": list(CoautoriaSubmissao.objects.filter(leitor__in=leitores).values(
            "submissao__titulo", "estado", "decidida_em", "orcid",
        )),
    }


@transaction.atomic
def _confirmar(pedido, acao):
    pedido = PedidoPrivacidade.objects.select_for_update().get(pk=pedido.pk)
    if acao == "cancelar":
        if pedido.estado != Estado.CONFIRMADO or pedido.executar_apos <= timezone.now():
            return None
        pedido.estado = Estado.CANCELADO
        pedido.save(update_fields=["estado"])
        return "cancelado"
    if pedido.estado != Estado.PENDENTE:
        return None
    pedido.confirmado_em = timezone.now()
    if pedido.tipo == Tipo.EXCLUIR:
        pedido.estado = Estado.CONFIRMADO
        pedido.executar_apos = pedido.confirmado_em + timedelta(days=settings.OWNPAPER_PRIVACIDADE_PRAZO_DIAS)
        pedido.save(update_fields=["estado", "executar_apos", "confirmado_em"])
        EmailFila.objects.create(
            destinatario=pedido.email,
            assunto="Solicitação de exclusão confirmada",
            texto=f"Se desejar cancelar antes da execução, use este link.\n\n{_link(pedido.pk, 'cancelar')}",
            expira_em=min(pedido.executar_apos, pedido.confirmado_em + timedelta(days=30)),
        )
        return "agendado"
    dados = _dados(pedido.email)
    pedido.estado = Estado.CONCLUIDO
    pedido.concluido_em = pedido.confirmado_em
    pedido.save(update_fields=["estado", "concluido_em", "confirmado_em"])
    registrar("privacidade_exportada", alvo=pedido)
    return dados


@never_cache
@require_http_methods(["GET", "POST"])
def confirmar(request, token):
    try:
        dados = signing.loads(token, salt=SAL, max_age=timedelta(days=30))
    except signing.BadSignature:
        dados = {}
    acao = dados.get("acao")
    pedido = None
    if acao == "confirmar":
        pedido = PedidoPrivacidade.objects.filter(pk=dados["pk"], estado=Estado.PENDENTE).first()
        if pedido and timezone.now() - pedido.criado_em > timedelta(hours=48):
            pedido = None
    elif acao == "cancelar":
        pedido = PedidoPrivacidade.objects.filter(
            pk=dados["pk"], estado=Estado.CONFIRMADO, executar_apos__gt=timezone.now(),
        ).first()

    resultado = _confirmar(pedido, acao) if pedido and request.method == "POST" else None
    if isinstance(resultado, dict):
        resposta = JsonResponse(resultado, headers={"Content-Disposition": 'attachment; filename="meus-dados.json"'})
    elif resultado:
        texto = "Solicitação cancelada." if resultado == "cancelado" else "Exclusão agendada. Confira seu e-mail."
        messages.success(request, texto)
        resposta = redirect("editorial:pedido_privacidade")
    else:
        resposta = render(request, "editorial/pedido_confirmar.html", {"pedido": pedido, "acao": acao})
    resposta.headers["Referrer-Policy"] = "no-referrer"
    return resposta


@transaction.atomic
def _executar_exclusao(pk):
    pedido = PedidoPrivacidade.objects.select_for_update().filter(
        pk=pk, estado=Estado.CONFIRMADO, tipo=Tipo.EXCLUIR, executar_apos__lte=timezone.now(),
    ).first()
    if pedido is None:
        return False
    email = pedido.email
    anonimo = f"{uuid4().hex}@anon.example"
    contas = get_user_model().objects.select_for_update(of=("self",)).filter(perfil_leitor__email=email, is_staff=False)
    ids_contas = list(contas.values_list("pk", flat=True))
    leitores = list(Leitor.objects.select_for_update().filter(email=email))
    if leitores:
        Comentario.objects.filter(autor__in=leitores).update(autor=None)
        Avaliacao.objects.filter(autor__in=leitores).update(autor=None)
        SessaoQuiz.objects.filter(leitor__in=leitores).update(leitor=None, navegador=None)
        HistoricoQuiz.objects.filter(leitor__in=leitores).update(leitor=None)
        Submissao.objects.filter(leitor__in=leitores).update(
            leitor=None, orcid="", orcid_publicacao_obrigatorio=False, nome_publico="", mini_bio="",
        )
        CoautoriaSubmissao.objects.filter(leitor__in=leitores).update(leitor=None, estado=Coautoria.Estado.REJEITADA, orcid="")
        for autor in Autor.objects.select_for_update().filter(leitor__in=leitores):
            Autor.objects.filter(pk=autor.pk).update(
                leitor=None, slug=f"autoria-{uuid4().hex}", nome_completo="Autoria anonimizada",
                nome_exibicao="", identificacao_publica=Autor.Identificacao.NOME, mini_bio="", foto=None,
                orcid="", exibir_orcid=False, email="", instagram="", mastodon="", lattes_url="",
                ficha_liberada=False, ficha_publicada_em=None,
            )
        IdentidadeLeitor.objects.filter(leitor__in=leitores).delete()
        Leitor.objects.filter(pk__in=[leitor.pk for leitor in leitores]).update(
            email=anonimo, nome="Leitor", nome_usuario="", username_legado="", orcid="", exibir_orcid=False,
            orcid_busca_coautoria=False, ativo=False, usuario=None,
        )
        get_user_model().objects.filter(pk__in=ids_contas).update(
            email=anonimo, username=f"anonimo{uuid4().hex}", first_name="", last_name="", is_active=False, password="!",
        )
    InscritoNewsletter.objects.filter(email=email).delete()
    AcessoLeitor.objects.filter(email=email).delete()
    MensagemContato.objects.filter(email__iexact=email).delete()
    fila = EmailFila.objects.filter(destinatario__iexact=email)
    fila.filter(estado=EmailFila.Estado.PENDENTE).update(estado=EmailFila.Estado.CANCELADO)
    fila.update(destinatario=anonimo, texto="", html="", copia="")
    EmailFila.objects.filter(copia__iexact=email).update(copia="")
    pedido.estado = Estado.CONCLUIDO
    pedido.concluido_em = timezone.now()
    pedido.save(update_fields=["estado", "concluido_em"])
    pedidos = PedidoPrivacidade.objects.filter(email=email)
    pedidos.filter(estado__in=[Estado.PENDENTE, Estado.CONFIRMADO]).update(estado=Estado.CANCELADO)
    pedidos.update(email=anonimo)
    registrar("privacidade_executada", alvo=pedido)
    return True


def processar():
    pendentes = PedidoPrivacidade.objects.filter(
        estado=Estado.CONFIRMADO, tipo=Tipo.EXCLUIR, executar_apos__lte=timezone.now(),
    ).values_list("pk", flat=True)
    return sum(_executar_exclusao(pk) for pk in pendentes.iterator())


@painel_required
@require_safe
def painel(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    return render(request, "editorial/pedidos_privacidade.html", {
        "pagina": pagina_de(request, PedidoPrivacidade.objects.all()),
    })
