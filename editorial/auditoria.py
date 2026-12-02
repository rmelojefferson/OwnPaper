import hashlib
import json
from datetime import datetime

from django.db import transaction
from django.utils import timezone

from .models import AuditLog, CabecaAuditoria
from .rede import ip_da_requisicao


def calcular_hash(log):
    campos = (
        "sequencia", "hash_anterior", "usuario_id_ref", "usuario_email", "usuario_username",
        "acao", "alvo_tipo", "alvo_id", "alvo_repr", "ip", "detalhes", "criado_em", "assinado_em",
    )
    payload = {"versao": "ownpaper-audit-v1"}
    for campo in campos:
        valor = getattr(log, campo)
        payload[campo] = valor.isoformat() if isinstance(valor, datetime) else valor or ""
    serializado = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(serializado.encode("utf-8")).hexdigest()


@transaction.atomic
def registrar(acao, *, usuario=None, alvo=None, request=None, detalhes=""):
    cabeca = CabecaAuditoria.objects.select_for_update().get(pk=1)
    agora = timezone.now()
    ip = ip_da_requisicao(request) if request is not None else ""
    registro = AuditLog(
        usuario=usuario,
        usuario_id_ref=usuario.pk if usuario is not None else None,
        usuario_email=usuario.email if usuario is not None else "",
        usuario_username=usuario.username if usuario is not None else "",
        acao=acao,
        alvo_tipo=alvo._meta.label_lower if alvo is not None else "",
        alvo_id=str(alvo.pk) if alvo is not None else "",
        alvo_repr=str(alvo)[:255] if alvo is not None else "",
        ip=ip[:64],
        detalhes=detalhes,
        criado_em=agora,
        assinado_em=agora,
        sequencia=cabeca.sequencia + 1,
        hash_anterior=cabeca.hash_registro,
    )
    registro.hash_registro = calcular_hash(registro)
    registro.save()
    cabeca.sequencia = registro.sequencia
    cabeca.hash_registro = registro.hash_registro
    cabeca.save(update_fields=["sequencia", "hash_registro"])
    return registro


@transaction.atomic
def verificar():
    cabeca = CabecaAuditoria.objects.select_for_update().get(pk=1)
    anterior = ""
    total = 0
    for total, log in enumerate(AuditLog.objects.order_by("sequencia").iterator(), start=1):
        if log.sequencia != total or log.hash_anterior != anterior or log.hash_registro != calcular_hash(log):
            return {"ok": False, "sequencia": log.sequencia}
        anterior = log.hash_registro
    if cabeca.sequencia != total or cabeca.hash_registro != anterior:
        return {"ok": False, "sequencia": cabeca.sequencia}
    return {"ok": True, "sequencia": total}
