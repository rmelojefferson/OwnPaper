import logging
import re

from django.core.mail import EmailMultiAlternatives, get_connection
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from .auditoria import registrar
from .documentos_editaveis import MIMES
from .models import ArquivoSubmissao, EmailFila, InscritoNewsletter, InteracaoContato, MensagemContato

logger = logging.getLogger(__name__)
Estado = EmailFila.Estado
_ASSUNTO_CODIGO_LEITOR = "Código de acesso a "
_TEXTO_CODIGO_LEITOR = "Seu código de acesso é "
LIMITE_ANEXOS_REVISAO = 15 * 1024 * 1024


def enfileirar_codigo_leitor(email, codigo, *, site, expira_em):
    EmailFila.objects.create(
        destinatario=email, assunto=f"{_ASSUNTO_CODIGO_LEITOR}{site}",
        texto=f"{_TEXTO_CODIGO_LEITOR}{codigo}. Ele expira em 15 minutos.", expira_em=expira_em,
    )


def _assunto_para_envio(item):
    # O código já expira junto com o corpo. Acrescente-o ao assunto somente na entrega.
    if item.expira_em and item.assunto.startswith(_ASSUNTO_CODIGO_LEITOR) and item.texto.startswith(_TEXTO_CODIGO_LEITOR):
        codigo = item.texto.removeprefix(_TEXTO_CODIGO_LEITOR).partition(".")[0]
        if re.fullmatch(r"[0-9]{6}", codigo):
            return f"{codigo} — {item.assunto}"
    return item.assunto


def _anexar_revisao(email, item):
    from .midias import _storage

    revisoes = list(ArquivoSubmissao.objects.filter(envio=item).select_related("arquivo").order_by("pk"))
    if sum(revisao.arquivo.tamanho for revisao in revisoes) > LIMITE_ANEXOS_REVISAO:
        return
    for indice, revisao in enumerate(revisoes, start=1):
        midia = revisao.arquivo
        extensao = midia.nome_arquivo.rpartition(".")[2]
        if not midia.confidencial or MIMES.get(extensao) != midia.content_type:
            raise ValueError("O anexo da revisão não é um documento privado válido.")
        sufixo = f"-{indice}" if len(revisoes) > 1 else ""
        with _storage().open(midia.nome_arquivo, "rb") as arquivo:
            email.attach(f"revisao-editorial{sufixo}.{extensao}", arquivo.read(), midia.content_type)


@transaction.atomic
def _reservar():
    queryset = EmailFila.objects.filter(estado=Estado.PENDENTE).filter(
        Q(expira_em__isnull=True) | Q(expira_em__gt=timezone.now()),
    )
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
    campos = ["estado", "erro"]
    if item.expira_em and not erro:
        item.texto = item.html = ""
        campos.extend(["texto", "html"])
    item.save(update_fields=campos)
    registrar("email_falhou" if erro else "email_enviado", usuario=contato.usuario if contato else None, alvo=item)


def processar_fila(limite=100):
    expirados = EmailFila.objects.filter(expira_em__lte=timezone.now())
    expirados.filter(estado=Estado.PENDENTE).update(estado=Estado.CANCELADO, erro="Mensagem expirada.")
    expirados.filter(estado__in=[Estado.CANCELADO, Estado.FALHOU]).exclude(texto="", html="").update(texto="", html="")
    if not limite or not EmailFila.objects.filter(estado=Estado.PENDENTE).exists():
        return 0
    transporte = get_connection()
    try:
        transporte.open()
    except (OSError, ValueError) as exc:
        logger.warning("Transporte de e-mail indisponível (%s). A fila foi preservada.", type(exc).__name__)
        return 0
    try:
        return _enviar(limite, transporte)
    finally:
        transporte.close()


def _enviar(limite, transporte):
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
            subject=_assunto_para_envio(item), body=item.texto, to=[item.destinatario],
            bcc=[item.copia] if item.copia and item.copia != item.destinatario else [],
            connection=transporte,
        )
        if item.html:
            email.attach_alternative(item.html, "text/html")
        erro = ""
        try:
            _anexar_revisao(email, item)
            if email.send() != 1:
                erro = "O provedor não confirmou o envio."
        except ConnectionRefusedError:
            EmailFila.objects.filter(pk=item.pk, estado=Estado.ENVIANDO).update(
                estado=Estado.PENDENTE, erro="Conexão SMTP recusada. Novo envio pendente.",
            )
            logger.warning("Conexão SMTP recusada. Item %s devolvido à fila.", item.pk)
            break
        except Exception as exc:
            erro = f"Falha de envio ({type(exc).__name__})."
            logger.warning("Falha no envio do item %s (%s).", item.pk, type(exc).__name__)
        _concluir(item, erro=erro)
        processados += 1
    return processados
