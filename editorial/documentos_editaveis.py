import json
import os
import shutil
import subprocess
from pathlib import PurePosixPath
from urllib.parse import urlsplit
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from django.core.exceptions import ValidationError


MIMES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "odt": "application/vnd.oasis.opendocument.text",
}
ACEITOS = ".docx,.odt"
LIMITE_BYTES = 10 * 1024 * 1024
ATRIBUTOS_SELETOR_EDITAVEL = {"accept": ACEITOS, "data-limite-arquivo": LIMITE_BYTES}
_CONTEUDO_WORD = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
_TIPOS_XML = "{http://schemas.openxmlformats.org/package/2006/content-types}"
_CORPO_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}document"
_CORPO_WRITER = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}document-content"
_DESTINO = "{http://www.w3.org/1999/xlink}href"
_IMAGEM = "{urn:oasis:names:tc:opendocument:xmlns:drawing:1.0}image"


def _xml(pacote, nome):
    conteudo = pacote.read(nome)
    texto = conteudo.decode("utf-16" if conteudo.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
    if "<!DOCTYPE" in texto or "<!ENTITY" in texto:
        raise ValidationError("O documento contém declarações XML incompatíveis.")
    return ElementTree.fromstring(texto)


def _validar_pacote(pacote):
    entradas = pacote.infolist()
    if len(entradas) > 2000 or sum(item.file_size for item in entradas) > 80 * 1024 * 1024:
        raise ValidationError("O documento contém conteúdo compactado acima do limite.")
    vistos = set()
    for item in entradas:
        nome = item.filename.casefold().rstrip("/")
        partes = PurePosixPath(nome).parts
        if (
            not partes or nome.startswith("/") or "\\" in nome or ":" in nome or ".." in partes
            or nome in vistos or item.flag_bits & 1 or (item.external_attr >> 16) & 0o170000 == 0o120000
        ):
            raise ValidationError("O documento tem arquivos internos inválidos ou protegidos.")
        if any(p in {"activex", "embeddings", "basic", "scripts"} or p.startswith("vbaproject") for p in partes):
            raise ValidationError("Envie um documento sem macros, controles ativos ou objetos anexos.")
        vistos.add(nome)


def _validar_vinculos(pacote, corpo, extensao):
    nomes = set(pacote.namelist())
    if extensao == "docx":
        for nome in nomes:
            if not nome.endswith(".rels"):
                continue
            for relacao in _xml(pacote, nome):
                if relacao.get("TargetMode", "").casefold() != "external":
                    continue
                alvo = urlsplit(relacao.get("Target", ""))
                if not (relacao.get("Type", "").endswith("/hyperlink") and alvo.scheme in {"https", "http", "mailto"}):
                    raise ValidationError("Incorpore ao documento as imagens e os recursos vinculados externamente.")
    for elemento in corpo.iter():
        tag = elemento.tag.rsplit("}", 1)[-1].casefold()
        if tag in {"oleobject", "object-ole", "altchunk", "script", "event-listener", "dde-connection"}:
            raise ValidationError("Envie um documento sem macros, controles ativos ou objetos anexos.")
        if elemento.tag == _IMAGEM and (alvo := elemento.get(_DESTINO)) and alvo.removeprefix("./") not in nomes:
            raise ValidationError("Incorpore as imagens externas ao documento antes de enviar.")


def _pandoc(*opcoes, dados=None, sandbox=True, cwd=None):
    isolamento = ["--sandbox"] if sandbox else []
    try:
        resultado = subprocess.run(
            ["pandoc", *isolamento, *opcoes, "+RTS", "-M256M", "-RTS"],
            input=dados, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=12, check=True,
            env={"PATH": os.defpath, "LANG": "C.UTF-8"}, cwd=cwd,
        )
    except (OSError, subprocess.SubprocessError) as erro:
        raise ValidationError("Não foi possível preparar uma cópia segura do manuscrito. Salve-o novamente como DOCX ou ODT.") from erro
    if len(resultado.stdout) > 4_000_000:
        raise ValidationError("O manuscrito tem conteúdo demais para ser processado de uma vez.")
    return resultado.stdout


def _limpar_conteudo(no):
    if isinstance(no, list):
        return [_limpar_conteudo(item) for item in no]
    if not isinstance(no, dict):
        return no
    tipo, conteudo = no.get("t"), no.get("c")
    if tipo == "Image":
        raise ValidationError("Envie as imagens no campo Imagens da proposta, separadas do manuscrito.")
    if tipo == "RawInline":
        return {"t": "Str", "c": ""}
    if tipo == "RawBlock":
        return {"t": "Null"}
    if tipo == "Link":
        alvo = conteudo[2][0]
        if not alvo.startswith("#") and urlsplit(alvo).scheme not in {"http", "https", "mailto"}:
            return {"t": "Span", "c": [["", [], []], _limpar_conteudo(conteudo[1])]}
    return {**no, "c": _limpar_conteudo(conteudo)} if "c" in no else no


def _regravar_manuscrito(entrada, saida, extensao):
    opcoes = ["--track-changes=accept"] if extensao == "docx" else []
    documento = json.loads(_pandoc("-f", extensao, "-t", "json", *opcoes, str(entrada)))
    documento["meta"] = {}
    documento["blocks"] = _limpar_conteudo(documento["blocks"])
    copia = json.dumps(documento).encode()
    # O escritor usa os estilos do sistema. Sua única entrada é a estrutura já limpa, sem imagens nem conteúdo bruto.
    _pandoc("-f", "json", "-t", extensao, "-o", str(saida), dados=copia, sandbox=False, cwd=saida.parent)


def texto_para_previa(caminho, extensao):
    opcoes = ["--track-changes=accept"] if extensao == "docx" else []
    return _pandoc("-f", extensao, "-t", "html5", "--shift-heading-level-by=1", *opcoes, caminho).decode()


def documento_editavel(entrada, saida, extensao, *, preservar_revisao=False):
    if extensao not in MIMES:
        raise ValidationError("Envie um arquivo Word (.docx) ou Writer (.odt).")
    try:
        with ZipFile(entrada) as pacote:
            _validar_pacote(pacote)
            if extensao == "docx":
                tipos = _xml(pacote, "[Content_Types].xml")
                corpo = _xml(pacote, "word/document.xml")
                valido = corpo.tag == _CORPO_WORD and any(
                    item.get("PartName") == "/word/document.xml" and item.get("ContentType") == _CONTEUDO_WORD
                    for item in tipos.findall(f"{_TIPOS_XML}Override")
                )
            else:
                corpo = _xml(pacote, "content.xml")
                valido = corpo.tag == _CORPO_WRITER and pacote.read("mimetype") == MIMES[extensao].encode()
            if not valido or pacote.testzip() is not None:
                raise ValidationError("Não foi possível reconhecer um documento Word ou Writer válido.")
            _validar_vinculos(pacote, corpo, extensao)
            if not preservar_revisao and any(
                item.startswith("word/media/" if extensao == "docx" else "Pictures/") and not item.endswith("/")
                for item in pacote.namelist()
            ):
                raise ValidationError("Envie as imagens no campo Imagens da proposta, separadas do manuscrito.")
        if preservar_revisao:
            shutil.copyfile(entrada, saida)
        else:
            _regravar_manuscrito(entrada, saida, extensao)
    except (BadZipFile, KeyError, OSError, RuntimeError, NotImplementedError, ValueError, ElementTree.ParseError) as erro:
        raise ValidationError("Não foi possível ler o documento. Salve-o novamente como DOCX ou ODT.") from erro
    return extensao, MIMES[extensao]
