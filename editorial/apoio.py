from binascii import crc_hqx
from io import BytesIO

import qrcode
from django.core.exceptions import ValidationError
from qrcode.image.pil import PilImage

from . import padroes_site
from .models import ArquivoMidia


SERVICOS = (
    ("PagBank", "apoio_pagseguro", padroes_site.PAGBANK),
    ("PayPal", "apoio_paypal", padroes_site.PAYPAL),
    ("Buy Me a Coffee", "apoio_buymeacoffee", padroes_site.BUY_ME_A_COFFEE),
    ("APOIA.se", "apoio_apoiase", padroes_site.APOIA_SE),
    ("Ko-fi", "apoio_kofi", padroes_site.KO_FI),
    ("Outra forma de apoio", "apoio_link", ""),
)


def _campos(conteudo):
    campos = {}
    while conteudo:
        codigo, tamanho = conteudo[:2], conteudo[2:4]
        if len(tamanho) != 2 or not codigo.isdigit() or not tamanho.isdigit() or codigo in campos:
            raise ValueError
        fim = 4 + int(tamanho)
        if fim == 4 or fim > len(conteudo):
            raise ValueError
        campos[codigo] = conteudo[4:fim]
        conteudo = conteudo[fim:]
    return campos


def chave_do_codigo_pix(codigo):
    try:
        bruto = codigo.encode("ascii")
        campos = _campos(bruto)
        crc = f"{crc_hqx(bruto[:-4], 0xFFFF):04X}".encode()
        if (campos.get(b"00") != b"01" or campos.get(b"01", b"11") != b"11" or campos.get(b"53") != b"986"
                or campos.get(b"58") != b"BR" or list(campos)[-1] != b"63" or campos[b"63"].upper() != crc):
            raise ValueError
        for identificador, valor in campos.items():
            if b"26" <= identificador <= b"51":
                conta = _campos(valor)
                if conta.get(b"00", b"").lower() == b"br.gov.bcb.pix" and conta.get(b"01") and b"25" not in conta:
                    return conta[b"01"].decode()
    except ValueError:
        pass
    raise ValidationError("Cole um Pix Copia e Cola de um QR Code estático válido, gerado no seu banco.", code="pix_invalido")


def imagem_pix(codigo):
    arquivo = BytesIO()
    qrcode.make(codigo, image_factory=PilImage, box_size=7).save(arquivo, format="PNG")
    return arquivo.getvalue()


def servicos(config):
    return [
        {"nome": nome, "url": url, "exemplo": url.rstrip("/") == padrao.rstrip("/")}
        for nome, campo, padrao in SERVICOS if getattr(config, f"{campo}_ativo") and (url := getattr(config, campo))
    ]


def pix(config):
    if not config.apoio_pix_ativo:
        return {}
    chave = config.apoio_pix
    imagem = config.apoio_pix_qr
    if (imagem and imagem.tipo == ArquivoMidia.Tipo.IMAGEM and imagem.situacao == ArquivoMidia.Situacao.APROVADA
            and not imagem.confidencial):
        return {"chave": chave, "imagem": imagem}
    if config.apoio_pix_codigo:
        try:
            chave_legada = chave_do_codigo_pix(config.apoio_pix_codigo)
        except ValidationError:
            pass
        else:
            if not chave or chave.casefold() == chave_legada.casefold():
                return {"chave": chave or chave_legada, "codigo_legado": config.apoio_pix_codigo}
    return {"chave": chave}
