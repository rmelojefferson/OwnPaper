import json
import os
import stat
from datetime import datetime
from uuid import UUID, uuid5

from django.core.management.base import CommandError
from django.core.serializers.json import DjangoJSONEncoder

NAMESPACE_MIDIA = UUID("aa7fa5a8-edf1-403f-b5bc-34ddc9e752c9")


def id_midia_legada(tipo, pk):
    return str(uuid5(NAMESPACE_MIDIA, f"{tipo}:{pk}")) if pk is not None else None


class EncoderSemPerda(DjangoJSONEncoder):
    def default(self, value):
        if isinstance(value, datetime):
            return value.isoformat()
        return super().default(value)


def gravar_privado(arquivo, dados):
    try:
        fd = os.open(arquivo, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except OSError as erro:
        raise CommandError(f"Não foi possível criar o arquivo privado ({erro.strerror}).") from None

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as destino:
            json.dump(dados, destino, cls=EncoderSemPerda, ensure_ascii=False)
    except BaseException:
        arquivo.unlink()
        raise


def ler_privado(arquivo):
    with arquivo.open(encoding="utf-8") as origem:
        modo = os.fstat(origem.fileno()).st_mode
        if not stat.S_ISREG(modo) or modo & 0o077:
            raise CommandError("Use um arquivo privado regular com permissão 0600.")
        dados = json.load(origem)
    if not isinstance(dados, dict):
        raise CommandError("Formato de migração inválido.")
    return dados
