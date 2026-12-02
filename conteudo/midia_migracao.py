import re
from html import escape
from html.parser import HTMLParser

from django.core.management.base import CommandError
from wagtail.rich_text import expand_db_html

from config.arquivo_migracao import id_midia_legada


class _VinculosMidia(HTMLParser):
    def __init__(self, recursos, pagina_id):
        super().__init__(convert_charrefs=False)
        self.recursos = recursos
        self.pagina_id = pagina_id
        self.partes = []

    def _registrar(self, tipo, pk):
        if not re.fullmatch(r"[0-9]+", pk or ""):
            self._incompativel()
        identificador = id_midia_legada(tipo, int(pk))
        self.recursos.add(identificador)
        return identificador

    def _incompativel(self):
        raise CommandError(f"A página {self.pagina_id} usa mídia no texto em um formato incompatível.")

    def handle_starttag(self, tag, attrs):
        if tag == "embed":
            atributos = dict(attrs)
            if atributos.get("embedtype") != "image":
                self._incompativel()
            identificador = self._registrar("imagem", atributos.get("id"))
            self.partes.append(f"[[m:{identificador}]]")
        elif tag == "a" and dict(attrs).get("linktype") == "document":
            identificador = self._registrar("documento", dict(attrs).get("id"))
            self.partes.append(f'<a href="/midias/{escape(identificador)}/">')
        elif tag in {"img", "iframe", "picture", "video", "audio", "object", "source"}:
            self._incompativel()
        else:
            self.partes.append(self.get_starttag_text())

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag != "embed":
            self.partes.append(f"</{tag}>")

    def handle_data(self, data):
        self.partes.append(data)

    def handle_entityref(self, name):
        self.partes.append(f"&{name};")

    def handle_charref(self, name):
        self.partes.append(f"&#{name};")


def migrar_html(campo, recursos, pagina_id):
    bruto = getattr(campo, "source", campo) or ""
    parser = _VinculosMidia(recursos, pagina_id)
    parser.feed(bruto)
    parser.close()
    return expand_db_html("".join(parser.partes))
