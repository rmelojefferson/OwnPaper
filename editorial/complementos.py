import re
from html import escape
from html.parser import HTMLParser

from django import forms
from django.core.validators import URLValidator

from .html import sanitizar_html
from .widgets import EditorTexto

TIPOS = {"n": "Nota", "r": "Referência", "c": "Crédito"}
SECOES = {"n": "Notas de rodapé", "r": "Referências", "c": "Créditos"}
PREFIXOS = {"n": "nota", "r": "ref", "c": "credito"}
MARCADOR = re.compile(r"\[\[\s*(?:([anrc]):\s*([\w -]{1,100})|m:\s*([0-9a-f-]{36}))\s*\]\]", re.IGNORECASE)
URL_HTTP = URLValidator(schemes=["http", "https"])


def _chave(texto):
    return "-".join(texto.strip().casefold().split())


class ComplementoForm(forms.Form):
    tipo = forms.ChoiceField(choices=[("", "Selecione um tipo"), *TIPOS.items()], label="Tipo")
    marcadores = forms.CharField(
        label="Marcadores", max_length=200,
        help_text="Use um identificador curto, como 1 ou estudo-2026. Separe identificadores por vírgulas. No editor visual, selecione o trecho e use Nota, Referência ou Crédito.",
    )
    titulo = forms.CharField(label="Título", max_length=500, required=False)
    texto = forms.CharField(label="Texto", max_length=8000, widget=EditorTexto("Texto do complemento", rows=3))
    url = forms.CharField(label="Endereço da fonte", max_length=500, validators=[URL_HTTP], required=False)

    def clean_texto(self):
        return sanitizar_html(self.cleaned_data["texto"])

    def clean_marcadores(self):
        partes = re.split(r"[,;\s]+", self.cleaned_data["marcadores"])
        chaves = list(dict.fromkeys(parte.casefold() for parte in partes if parte))
        if not chaves or any(not re.fullmatch(r"[\w-]{1,30}", chave) for chave in chaves):
            raise forms.ValidationError("Use letras, números, sublinhados ou hífens em cada marcador.")
        return chaves


class BaseComplementos(forms.BaseFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        vistos = set()
        for form in self.forms:
            dados = form.cleaned_data
            if not dados or dados.get("DELETE"):
                continue
            chaves = {(dados["tipo"], chave) for chave in dados["marcadores"]}
            if chaves & vistos:
                form.add_error("marcadores", "Este marcador já está associado a outro item deste tipo.")
            vistos |= chaves

    def registros(self):
        return [
            {campo: valor for campo, valor in dados.items() if campo != "DELETE"}
            for dados in self.cleaned_data if dados and not dados.get("DELETE")
        ]


ComplementoFormSet = forms.formset_factory(
    ComplementoForm, formset=BaseComplementos, extra=2, max_num=100, validate_max=True,
    can_delete=True, can_delete_extra=False,
)


class _MarcadoresTexto(HTMLParser):
    def __init__(self, chaves, midias):
        super().__init__(convert_charrefs=False)
        self.chaves = chaves
        self.midias = midias
        self.partes = []
        self.aparicoes = {}
        self.ancoras = set()
        self.primeiros_marcadores = set()
        self.ignorar = 0

    def renderizar(self, html):
        self.partes.clear()
        self.ignorar = 0
        self.feed(sanitizar_html(html))
        self.close()
        return "".join(self.partes)

    def handle_starttag(self, tag, attrs):
        self.partes.append(self.get_starttag_text())
        if tag in {"a", "code", "pre"}:
            self.ignorar += 1

    def handle_endtag(self, tag):
        self.partes.append(f"</{tag}>")
        if tag in {"a", "code", "pre"} and self.ignorar:
            self.ignorar -= 1

    def handle_entityref(self, name):
        self.partes.append(f"&{name};")

    def handle_charref(self, name):
        self.partes.append(f"&#{name};")

    def handle_data(self, data):
        self.partes.append(data if self.ignorar else MARCADOR.sub(self._substituir, data))

    def _substituir(self, match):
        tipo, chave, midia = match.groups()
        if midia:
            return self.midias.get(midia.lower(), "")
        tipo, chave = tipo.casefold(), _chave(chave)
        if not chave:
            return match.group(0)
        if tipo == "a":
            if chave in self.ancoras:
                return ""
            self.ancoras.add(chave)
            return f'<span id="{escape(chave)}" class="ancora-editorial" data-ancora-editorial aria-hidden="true"></span>'
        item = self.chaves.get((tipo, chave))
        if not item:
            return match.group(0)
        usos = self.aparicoes.setdefault(item["id"], [])
        ref = f"{item['id']}-origem-{len(usos) + 1}"
        usos.append(ref)
        legado = ""
        if (tipo, chave) not in self.primeiros_marcadores:
            self.primeiros_marcadores.add((tipo, chave))
            legado = f'<span id="{PREFIXOS[tipo]}-src-{escape(chave)}" aria-hidden="true"></span>'
        return (
            f'<sup class="marcador-editorial" id="{ref}">{legado}'
            f'<a data-complemento="{item["id"]}" href="#{PREFIXOS[tipo]}-{escape(chave)}" '
            f'aria-label="{escape(TIPOS[tipo])} {escape(chave)}">{escape(match.group(2).strip())}</a></sup>'
        )


def renderizar(corpo, complementos, *, resumo="", midias=None):
    itens = []
    chaves = {}
    for numero, original in enumerate(complementos, start=1):
        tipo = original["tipo"]
        marcadores = list(dict.fromkeys(filter(None, map(_chave, original["marcadores"]))))
        aliases = [f"{PREFIXOS[tipo]}-{chave}" for chave in marcadores if (tipo, chave) not in chaves]
        item = {
            **original, "id": f"complemento-{numero}", "rotulo": TIPOS[tipo],
            "aliases": aliases,
            "texto_html": sanitizar_html(original["texto"]),
        }
        itens.append(item)
        for chave in marcadores:
            chaves.setdefault((tipo, chave), item)

    parser = _MarcadoresTexto(chaves, midias or {})
    resumo_html = parser.renderizar(resumo)
    corpo_html = parser.renderizar(corpo)
    posicoes = {chave: posicao for posicao, chave in enumerate(parser.aparicoes)}
    itens.sort(key=lambda item: posicoes.get(item["id"], len(itens)))
    for item in itens:
        item["origens"] = parser.aparicoes.get(item["id"], [])
    grupos = [
        {"tipo": tipo, "titulo": titulo, "itens": [item for item in itens if item["tipo"] == tipo]}
        for tipo, titulo in SECOES.items()
    ]
    return {"corpo": corpo_html, "resumo": resumo_html, "complementos": itens, "grupos_complementos": grupos}
