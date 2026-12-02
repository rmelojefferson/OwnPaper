from copy import copy

from django import forms

from .html import sanitizar_html
from .widgets import EditorTexto

CAMPOS = ("titulo", "subtitulo", "resumo", "corpo", "seo_titulo", "seo_descricao", "palavras_chave")


class IdiomaForm(forms.Form):
    codigo = forms.RegexField(
        label="Código do idioma", regex=r"^[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})?$", max_length=16,
        help_text="Exemplos: en, es, fr-ca.",
    )
    rotulo = forms.CharField(label="Nome do idioma", max_length=80)
    titulo = forms.CharField(label="Título traduzido", max_length=255)
    subtitulo = forms.CharField(label="Subtítulo", max_length=255, required=False)
    resumo = forms.CharField(label="Resumo", required=False, widget=EditorTexto("Resumo traduzido", rows=3))
    corpo = forms.CharField(label="Corpo do texto", widget=EditorTexto("Texto traduzido", rows=8))
    seo_titulo = forms.CharField(label="Título para buscadores", max_length=255, required=False)
    seo_descricao = forms.CharField(
        label="Descrição para buscadores", required=False, widget=forms.Textarea(attrs={"rows": 3}),
    )
    palavras_chave = forms.CharField(label="Palavras-chave", max_length=500, required=False)

    def clean_codigo(self):
        codigo = self.cleaned_data["codigo"].lower()
        if codigo in {"pt", "pt-br"}:
            raise forms.ValidationError("Use os campos principais para o conteúdo em português.")
        return codigo

    def clean_corpo(self):
        corpo = sanitizar_html(self.cleaned_data["corpo"])
        if not corpo.strip():
            raise forms.ValidationError("Preencha o texto para esse idioma.")
        return corpo

    def clean_resumo(self):
        return sanitizar_html(self.cleaned_data["resumo"])


class BaseIdiomas(forms.BaseFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        codigos = set()
        for form in self.forms:
            item = form.cleaned_data
            if not item or item.get("DELETE"):
                continue
            codigo = item["codigo"]
            if codigo in codigos:
                form.add_error("codigo", "Já existe conteúdo para este idioma.")
            codigos.add(codigo)

    def registros(self):
        return [
            {campo: valor for campo, valor in item.items() if campo != "DELETE"}
            for item in self.cleaned_data if item and not item.get("DELETE")
        ]


IdiomasFormSet = forms.formset_factory(
    IdiomaForm, formset=BaseIdiomas, extra=1, max_num=20, validate_max=True,
    can_delete=True, can_delete_extra=False,
)


def selecionar_idioma(versao, codigo):
    codigo = (codigo or "").strip().lower()[:16]
    disponiveis = [{"codigo": "pt-br", "rotulo": "Português"}]
    escolhida = None
    if versao.idiomas:
        disponiveis.extend({"codigo": item["codigo"], "rotulo": item["rotulo"]} for item in versao.idiomas)
        escolhida = next((item for item in versao.idiomas if item["codigo"] == codigo), None)
    if not escolhida:
        return versao, {"idioma_atual": "pt-br", "idiomas": disponiveis}
    traduzida = copy(versao)
    for campo in CAMPOS:
        valor = escolhida.get(campo)
        if valor:
            setattr(traduzida, campo, valor)
    if "complementos" in escolhida:
        traduzida.complementos = escolhida["complementos"]
    return traduzida, {"idioma_atual": codigo, "idiomas": disponiveis}
