import io
import socket
import struct

from django.conf import settings
from django.core.exceptions import ValidationError


def verificar_fluxo(arquivo):
    if not settings.OWNPAPER_CLAMAV_ENABLED:
        return
    timeout = settings.OWNPAPER_CLAMAV_TIMEOUT
    try:
        with socket.create_connection((settings.OWNPAPER_CLAMAV_HOST, settings.OWNPAPER_CLAMAV_PORT), timeout=timeout) as conexao:
            conexao.sendall(b"zINSTREAM\0")
            for trecho in iter(lambda: arquivo.read(65536), b""):
                conexao.sendall(struct.pack("!I", len(trecho)) + trecho)
            conexao.sendall(struct.pack("!I", 0))
            resposta = bytearray()
            while len(resposta) < 4096 and b"\0" not in resposta:
                trecho = conexao.recv(4096 - len(resposta))
                if not trecho:
                    break
                resposta.extend(trecho)
            resultado = resposta.rstrip(b"\x00\r\n")
    except OSError as erro:
        raise ValidationError("ClamAV indisponível. Tente enviar o arquivo novamente.") from erro

    if resultado != b"stream: OK":
        raise ValidationError("Arquivo bloqueado pela verificação antivírus.")


def verificar_arquivo(conteudo):
    return verificar_fluxo(io.BytesIO(conteudo))
