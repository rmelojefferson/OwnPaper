import csv
import io
import re

from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.db import connection, transaction
from django.db.models import Exists, OuterRef, Q, Value
from django.db.models.functions import Lower
from django.utils.html import strip_tags
from django.utils.text import slugify

from .antivirus import verificar_arquivo
from .auditoria import registrar
from .exportacoes import resposta_csv
from .models import AutorRegistro, ImportacaoIndexador, RegistroIndexador


COLUNAS = (
    "titulo", "ano_publicacao", "dados_editoriais", "resumo", "palavras_chave",
    "doi", "url_acesso", "autores", "orcids", "ativo",
)
COLUNAS_PUBLICAS = (
    "titulo", "ano_publicacao", "dados_editoriais", "resumo", "autores", "orcids", "palavras_chave", "doi", "url_acesso",
)
ORDENACOES = {
    "recentes": ("-ano_publicacao", "titulo", "pk"),
    "antigos": ("ano_publicacao", "titulo", "pk"),
    "titulo_az": ("titulo", "pk"),
    "titulo_za": ("-titulo", "pk"),
}
MAX_BYTES = 5 * 1024 * 1024
MAX_LINHAS = 10_000
EXEMPLO = (
    "Título de exemplo", "2024", "Revista Exemplo, v. 1, n. 2", "Resumo de exemplo.",
    "palavra-chave um; palavra-chave dois", "10.0000/exemplo", "https://exemplo.com/artigo",
    "Autor Um; Autor Dois", "0000-0001-1111-1111; 0000-0002-2222-2222", "1",
)
VALIDADOR_URL = URLValidator(schemes=["http", "https"])
FORMATO_ORCID = r"[0-9]{4}-[0-9]{4}-[0-9]{4}-[0-9]{3}[0-9X]"


class BuscaIndexadorForm(forms.Form):
    q = forms.CharField(label="Buscar", max_length=250, required=False)
    ano_inicial = forms.RegexField(label="Período (ano) de", regex=r"^[0-9]{4}$", required=False,
                                  widget=forms.TextInput(attrs={"inputmode": "numeric", "maxlength": 4}))
    ano_final = forms.RegexField(label="Período (ano) até", regex=r"^[0-9]{4}$", required=False,
                                widget=forms.TextInput(attrs={"inputmode": "numeric", "maxlength": 4}))
    ordenar = forms.ChoiceField(label="Ordenar por", required=False, choices=(
        ("recentes", "Mais recentes"), ("antigos", "Mais antigos"),
        ("titulo_az", "Título A–Z"), ("titulo_za", "Título Z–A"),
    ))


class ImportarIndexadorForm(forms.Form):
    arquivo_csv = forms.FileField(
        label="Arquivo CSV", widget=forms.ClearableFileInput(attrs={"accept": ".csv,text/csv"}),
    )


class RegistroForm(forms.ModelForm):
    versao = forms.CharField(required=False, widget=forms.HiddenInput)

    class Meta:
        model = RegistroIndexador
        fields = COLUNAS[:7] + ("ativo",)
        widgets = {
            "resumo": forms.Textarea(attrs={"rows": 5}),
            "dados_editoriais": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.initial["versao"] = self.instance.atualizado_em.isoformat()
            self.fields["versao"].required = True

    def clean(self):
        dados = super().clean()
        for campo in COLUNAS[:6]:
            if campo in dados:
                dados[campo] = _texto(dados[campo])
        if not dados.get("titulo") and "titulo" in dados:
            self.add_error("titulo", "Informe o título da obra.")
        if dados.get("url_acesso"):
            try:
                VALIDADOR_URL(dados["url_acesso"])
            except ValidationError as erro:
                self.add_error("url_acesso", erro)
        if self.instance.pk and dados.get("versao") != self.initial["versao"]:
            raise ValidationError("O registro mudou. Reabra o formulário antes de editar.")
        doi = dados.get("doi")
        if doi and RegistroIndexador.objects.filter(doi__iexact=doi).exclude(pk=self.instance.pk).exists():
            self.add_error("doi", "Já existe um registro com este DOI.")
        return dados


class AutorRegistroForm(forms.ModelForm):
    class Meta:
        model = AutorRegistro
        fields = ("nome", "orcid", "ordem")
        labels = {"orcid": "ORCID"}

    def clean_orcid(self):
        orcid = self.cleaned_data["orcid"].upper()
        if orcid and not re.fullmatch(FORMATO_ORCID, orcid):
            raise ValidationError("Informe o ORCID no formato 0000-0000-0000-0000.")
        return orcid


AutoresRegistroFormSet = forms.inlineformset_factory(
    RegistroIndexador, AutorRegistro, form=AutorRegistroForm, extra=3, max_num=100, absolute_max=100, validate_max=True,
)


def _texto(valor):
    texto = strip_tags(valor.strip())
    texto = "".join(char for char in texto if char.isprintable() or char in "\n\t")
    texto = re.sub(r"[ \t]+", " ", texto)
    return re.sub(r"\n{3,}", "\n\n", texto).strip()


def ler_csv(arquivo, *, colunas=COLUNAS):
    if not arquivo.name.lower().endswith(".csv"):
        raise ValidationError("Selecione um arquivo .csv.")
    if arquivo.size > MAX_BYTES:
        raise ValidationError("O CSV deve ter até 5 MB.")
    conteudo = arquivo.read(MAX_BYTES + 1)
    if not conteudo or b"\0" in conteudo or len(conteudo) > MAX_BYTES:
        raise ValidationError("O CSV está vazio, corrompido ou excede 5 MB.")
    verificar_arquivo(conteudo)
    for codificacao in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            texto = conteudo.decode(codificacao)
            break
        except UnicodeDecodeError:
            continue
    leitor = csv.reader(io.StringIO(texto, newline=""), strict=True)
    try:
        cabecalho = [coluna.strip() for coluna in next(leitor, [])]
        if len(cabecalho) != len(colunas) or set(cabecalho) != set(colunas):
            raise ValidationError("O cabeçalho deve conter exatamente as colunas do modelo CSV.")
        linhas = []
        for fila in leitor:
            if len(linhas) >= MAX_LINHAS:
                raise ValidationError(f"O CSV deve ter até {MAX_LINHAS} registros.")
            linhas.append((leitor.line_num, fila))
    except csv.Error as erro:
        raise ValidationError(f"Formato CSV inválido perto da linha {leitor.line_num}.") from erro
    return cabecalho, linhas


def _campos(linha):
    titulo = linha["titulo"]
    if not titulo:
        raise ValidationError("Título obrigatório.")
    url_acesso = linha["url_acesso"]
    if url_acesso:
        VALIDADOR_URL(url_acesso)
    return {
        "titulo": titulo[:500],
        "ano_publicacao": linha["ano_publicacao"][:20],
        "dados_editoriais": linha["dados_editoriais"],
        "resumo": linha["resumo"],
        "palavras_chave": linha["palavras_chave"][:500],
        "doi": linha["doi"][:255],
        "url_acesso": url_acesso,
        "ativo": linha["ativo"].lower() not in {"0", "false", "nao", "não", "inativo"},
    }


def _salvar_registro(campos, existente):
    if existente is not None:
        for chave, valor in campos.items():
            setattr(existente, chave, valor)
        existente.save()
        existente.autores.all().delete()
        return existente
    return RegistroIndexador.objects.create(slug=slug_disponivel(campos["titulo"]), **campos)


def slug_disponivel(titulo):
    base = slugify(titulo)[:230] or "registro"
    slug, contador = base, 2
    while RegistroIndexador.objects.filter(slug=slug).exists():
        slug = f"{base}-{contador}"
        contador += 1
    return slug


def _registrar_autores(registro, linha, numero, avisos):
    nomes = [_texto(nome) for nome in linha["autores"].split(";")]
    orcids = [_texto(orcid).upper() for orcid in linha["orcids"].split(";")]
    autores = []
    for i, nome in enumerate(nomes):
        if not nome:
            continue
        orcid = orcids[i] if i < len(orcids) else ""
        if orcid and not re.fullmatch(FORMATO_ORCID, orcid):
            avisos.append(f"Linha {numero}. ORCID inválido.")
            orcid = ""
        autores.append(AutorRegistro(registro=registro, nome=nome[:1000], orcid=orcid, ordem=i))
    AutorRegistro.objects.bulk_create(autores)


def importar_csv(usuario, arquivo):
    cabecalho, linhas = ler_csv(arquivo)
    return _importar_linhas(usuario, cabecalho, linhas)


def bloquear_registros():
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("LOCK TABLE editorial_registroindexador IN SHARE ROW EXCLUSIVE MODE")


@transaction.atomic
def _importar_linhas(usuario, cabecalho, linhas):
    bloquear_registros()
    resultado = ImportacaoIndexador(usuario=usuario)
    avisos = []
    for numero, valores in linhas:
        if len(valores) != len(COLUNAS) or any(len(valor) > 20000 for valor in valores):
            resultado.ignorados += 1
            avisos.append(f"Linha {numero}. Confira a quantidade de colunas e o tamanho dos campos.")
            continue
        linha = {chave: _texto(valor) for chave, valor in zip(cabecalho, valores)}
        if all(linha[chave] == exemplo for chave, exemplo in zip(COLUNAS, EXEMPLO)):
            resultado.ignorados += 1
            continue
        try:
            campos = _campos(linha)
        except ValidationError as erro:
            resultado.ignorados += 1
            avisos.append(f"Linha {numero}. {erro.messages[0]}")
            continue
        doi = campos["doi"]
        existente = None
        if doi:
            existente = RegistroIndexador.objects.alias(doi_ci=Lower("doi")).filter(doi_ci=Lower(Value(doi))).first()
        registro = _salvar_registro(campos, existente)
        _registrar_autores(registro, linha, numero, avisos)
        if existente is None:
            resultado.criados += 1
        else:
            resultado.atualizados += 1
    resultado.save()
    registrar("indexador_csv_importado", usuario=usuario, alvo=resultado)
    return resultado, avisos


def procurar(dados, query, *, todos=False):
    registros = RegistroIndexador.objects.prefetch_related("autores")
    if todos:
        return registros.order_by("titulo", "pk")
    registros = registros.filter(ativo=True)
    filtro = None
    termos = [
        (query.get(f"termo_{i}", "").strip()[:250], query.get(f"operador_{i}", "and"))
        for i in range(1, 6)
    ]
    termos = [(texto, operador) for texto, operador in termos if texto]
    if not termos and dados.get("q"):
        termos = [(dados["q"], "and")]
    for termo, operador in termos:
        filtro_autor = AutorRegistro.objects.filter(registro_id=OuterRef("pk")).filter(
            Q(nome__icontains=termo) | Q(orcid__icontains=termo),
        )
        condicao = Q(Exists(filtro_autor))
        for campo in ("titulo", "dados_editoriais", "resumo", "palavras_chave", "doi"):
            condicao |= Q(**{f"{campo}__icontains": termo})
        if filtro is None:
            filtro = condicao
        elif operador == "or":
            filtro |= condicao
        else:
            filtro &= condicao
    if filtro is not None:
        registros = registros.filter(filtro)
    inicio, fim = dados.get("ano_inicial"), dados.get("ano_final")
    if inicio and fim:
        inicio, fim = sorted((inicio, fim))
    if inicio:
        registros = registros.filter(ano_publicacao__gte=inicio)
    if fim:
        registros = registros.filter(ano_publicacao__lte=fim)
    return registros.order_by(*ORDENACOES.get(dados.get("ordenar"), ORDENACOES["recentes"]))


def exportar(registros=None, *, publico=False):
    def linhas():
        if registros is None:
            yield EXEMPLO
            return
        for registro in registros.iterator(chunk_size=500):
            autores = registro.autores.all()
            dados = {coluna: getattr(registro, coluna) for coluna in COLUNAS if coluna not in {"autores", "orcids"}}
            dados.update(
                autores="; ".join(a.nome for a in autores), orcids="; ".join(a.orcid for a in autores),
                ativo="1" if registro.ativo else "0",
            )
            yield [dados[coluna] for coluna in colunas]

    colunas = COLUNAS_PUBLICAS if publico else COLUNAS
    nome = "indexador.csv" if registros is not None else "modelo_indexador.csv"
    return resposta_csv(nome, colunas, linhas())
