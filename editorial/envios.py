import logging

from django.core.mail import EmailMultiAlternatives
from django.db import connection, transaction
from django.utils import timezone

from .auditoria import registrar
from .models import EmailFila, InscritoNewsletter, InteracaoContato, MensagemContato

logger = logging.getLogger(__name__)
Estado = EmailFila.Estado


@transaction.atomic
def _reservar():
    queryset = EmailFila.objects.filter(estado=Estado.PENDENTE)
    if connection.features.has_select_for_update_skip_locked:
        queryset = queryset.select_for_update(skip_locked=True)
    else:
        queryset = queryset.select_for_update()
    item = queryset.first()
    if item is not None:
        item.estado = Estado.ENVIANDO
        item.tentado_em = timezone.now()
        item.save(update_fields=["estado", "tentado_em"])
    return item


@transaction.atomic
def _concluir(item, *, erro):
    contato = InteracaoContato.objects.filter(envio=item).select_related("usuario").first()
    if contato is not None:
        mensagem = MensagemContato.objects.select_for_update().get(pk=contato.mensagem_id)
        if not erro and contato.tipo == InteracaoContato.Tipo.RESPOSTA and mensagem.status in {
            MensagemContato.Status.NOVA, MensagemContato.Status.ANDAMENTO,
        }:
            mensagem.status = MensagemContato.Status.RESPONDIDA
            mensagem.save(update_fields=["status", "atualizada_em"])
    item.estado = Estado.FALHOU if erro else Estado.ENVIADO
    item.erro = erro
    item.save(update_fields=["estado", "erro"])
    registrar("email_falhou" if erro else "email_enviado", usuario=contato.usuario if contato else None, alvo=item)


def processar_fila(limite=100):
    processados = 0
    for _ in range(limite):
        item = _reservar()
        if item is None:
            break
        if item.campanha_id and not InscritoNewsletter.objects.filter(
            pk=item.inscrito_id, email=item.destinatario, ativo=True, consentimento=True,
        ).exists():
            EmailFila.objects.filter(pk=item.pk).update(estado=Estado.CANCELADO)
            processados += 1
            continue
        email = EmailMultiAlternatives(
            subject=item.assunto, body=item.texto, to=[item.destinatario],
            bcc=[item.copia] if item.copia and item.copia != item.destinatario else [],
        )
        if item.html:
            email.attach_alternative(item.html, "text/html")
        erro = ""
        try:
            if email.send() != 1:
                erro = "O provedor não confirmou o envio."
        except Exception as exc:
            erro = f"Falha de envio ({type(exc).__name__})."
            logger.warning("Falha no envio do item %s (%s).", item.pk, type(exc).__name__)
        _concluir(item, erro=erro)
        processados += 1
    return processados
