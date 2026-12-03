from collections.abc import Callable
from dataclasses import dataclass

from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Exists, OuterRef, Q, QuerySet
from django.shortcuts import render
from django.urls import reverse
from django.utils.html import strip_tags
from django.views.decorators.http import require_safe

from .busca import autores_com_termo, publicacoes_com_termo
from .contas import painel_required
from .models import (
    ArquivoMidia, Autor, CampanhaNewsletter, Categoria, Comentario, MensagemContato, PaginaInstitucional,
    PerguntaQuiz, Publicacao, RegistroIndexador, Submissao, Tag,
)
from .paginacao import pagina_de
from .permissoes import GRUPO_AUTOR, GRUPO_OPERADOR, GRUPO_REVISOR, publicacoes_visiveis, tem_papel
from .siteconfig import site_do_request


@dataclass(frozen=True)
class Fonte:
    rotulo: str
    registros: QuerySet
    titulo: str
    campos: tuple[str, ...]
    rota: str = ""
    data: str | None = None
    responsavel: str | None = None
    filtro: Callable[[str], Q] | None = None


def _materia_publica(termo):
    comentarios = Comentario.objects.filter(
        publicacao_id=OuterRef("pk"), estado=Comentario.Estado.APROVADO, texto__icontains=termo,
    )
    return publicacoes_com_termo(termo) | Q(Exists(comentarios), versao_publica__isnull=False)


def _fontes(user):
    admin = user.is_superuser
    autor = tem_papel(user, GRUPO_AUTOR)
    revisor = tem_papel(user, GRUPO_REVISOR)
    operador = tem_papel(user, GRUPO_OPERADOR)
    acessiveis = publicacoes_visiveis(user)
    materias_painel = acessiveis.select_related(None).select_related("versao_atual").only("versao_atual__titulo", "atualizada_em")
    publicadas = Publicacao.objects.filter(versao_publica__isnull=False).select_related("versao_publica").only(
        "versao_publica__titulo", "slug", "publicada_em",
    )
    versao_pagina = "versao_atual" if admin else "versao_publica"
    paginas = PaginaInstitucional.objects.select_related(versao_pagina).only(f"{versao_pagina}__titulo", "caminho", "atualizada_em")
    indexador = RegistroIndexador.objects.filter(ativo=True).only("titulo", "slug", "atualizado_em")
    campos_pagina = ("titulo", "resumo", "corpo", "seo_titulo", "seo_descricao")
    fontes = {
        "publicacoes": Fonte(
            "Publicações", materias_painel, "versao_atual__titulo",
            ("slug", "versao_atual__titulo", "versao_atual__subtitulo", "versao_atual__resumo", "versao_atual__corpo",
             "versao_atual__palavras_chave", "versao_atual__idiomas", "versao_atual__complementos"),
            rota="editorial:detalhe_painel", data="atualizada_em", responsavel="responsavel",
            filtro=_materia_publica,
        ),
        "paginas": Fonte(
            "Páginas", paginas if admin else paginas.filter(versao_publica__isnull=False),
            f"{versao_pagina}__titulo",
            ("caminho", *(f"versao_publica__{campo}" for campo in campos_pagina),
             *(f"versao_atual__{campo}" for campo in campos_pagina if admin)),
            rota="editorial:pagina_editar" if admin else "", data="atualizada_em",
            responsavel="versao_atual__criada_por" if admin else None,
        ),
        "indexador": Fonte(
            "Indexador", indexador, "titulo",
            ("titulo", "resumo", "doi", "palavras_chave", "dados_editoriais", "autores__nome"),
            data="atualizado_em",
        ),
        "autores": Fonte(
            "Autores", Autor.objects.select_related("usuario"), "assinatura_publica", ("mini_bio",),
            filtro=lambda termo: Q(pk__in=autores_com_termo(termo)),
        ),
        "categorias": Fonte(
            "Categorias", Categoria.objects.filter(situacao=Categoria.Situacao.APROVADA), "nome",
            ("nome", "slug", "descricao"), responsavel="criada_por",
        ),
        "tags": Fonte(
            "Tags", Tag.objects.filter(situacao=Tag.Situacao.APROVADA), "nome",
            ("nome", "slug", "descricao"), responsavel="criada_por",
        ),
    }
    if not admin:
        fontes["publicacoes_site"] = Fonte(
            "Publicações do site", publicadas.exclude(pk__in=acessiveis.order_by().values("pk")),
            "versao_publica__titulo", ("slug",), data="publicada_em", filtro=_materia_publica,
        )
    if autor or revisor:
        midias = ArquivoMidia.objects.filter(confidencial=False)
        perguntas = PerguntaQuiz.objects.all()
        if not revisor:
            midias = midias.filter(Q(autor=user) | Q(situacao=ArquivoMidia.Situacao.APROVADA))
            perguntas = perguntas.filter(Q(criada_por=user) | Q(estado=PerguntaQuiz.Estado.APROVADA))
        fontes["midia"] = Fonte(
            "Mídia", midias, "titulo", ("titulo",), rota="editorial:midia_detalhe", data="enviada_em", responsavel="autor",
        )
        fontes["quiz"] = Fonte(
            "Quiz", perguntas, "enunciado", ("enunciado", "explicacao", "opcoes__texto"),
            rota="editorial:quiz_pergunta", data="atualizada_em", responsavel="criada_por",
        )
    if operador:
        contatos = MensagemContato.objects.all() if admin else MensagemContato.objects.filter(responsavel=user)
        fontes["contato"] = Fonte(
            "Contato", contatos, "assunto", ("assunto", "nome", "email", "mensagem"),
            rota="editorial:contato_detalhe", data="criada_em", responsavel="responsavel",
        )
    if revisor:
        fontes["submissoes"] = Fonte(
            "Submissões", Submissao.objects.all(), "titulo", ("titulo", "resumo", "mensagem", "texto_final"),
            rota="editorial:submissao_detalhe", data="criada_em", responsavel="decidida_por",
        )
    if admin:
        fontes["usuarios"] = Fonte(
            "Usuários", get_user_model().objects.filter(is_staff=True, is_superuser=False), "username",
            ("username", "first_name", "last_name", "email"), rota="editorial:usuario_editar", data="date_joined", responsavel="pk",
        )
        fontes["campanhas"] = Fonte(
            "Campanhas da newsletter", CampanhaNewsletter.objects.all(), "titulo", ("titulo", "assunto", "corpo"),
            rota="editorial:newsletter_campanha", data="criada_em", responsavel="responsavel",
        )
    return fontes


class BuscaAdminForm(forms.Form):
    q = forms.CharField(
        label="Buscar no site e no painel", max_length=180, required=False,
        widget=forms.TextInput(attrs={"type": "search"}),
    )
    tipo = forms.ChoiceField(label="Área", required=False)
    meus = forms.BooleanField(label="Meus itens", required=False)
    de = forms.DateField(label="De", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    ate = forms.DateField(label="Até", required=False, widget=forms.DateInput(attrs={"type": "date"}))

    def __init__(self, *args, fontes, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["tipo"].choices = [
            ("", "Todas"), *((chave, fonte.rotulo) for chave, fonte in fontes.items()), ("site", "Seções do site"),
        ]


def _campo(registro, caminho):
    for nome in caminho.split("__"):
        registro = getattr(registro, nome, None)
    return registro


def _pesquisar_fonte(fonte, dados, user):
    registros = fonte.registros
    if dados["meus"]:
        if not fonte.responsavel:
            return ()
        registros = registros.filter(**{fonte.responsavel: user.pk})

    de, ate = dados["de"], dados["ate"]
    if (de or ate) and not fonte.data:
        return ()
    if de and ate:
        de, ate = sorted((de, ate))
    if de:
        registros = registros.filter(**{f"{fonte.data}__date__gte": de})
    if ate:
        registros = registros.filter(**{f"{fonte.data}__date__lte": ate})

    termo = dados["q"]
    if termo:
        condicao = fonte.filtro(termo) if fonte.filtro else Q()
        for campo in fonte.campos:
            condicao |= Q(**{f"{campo}__icontains": termo})
        registros = registros.filter(condicao).distinct()

    if fonte.data:
        registros = registros.order_by(f"-{fonte.data}", "-pk")
    return registros.iterator()


def _secoes(request, dados):
    if not dados["q"] or dados["meus"] or dados["de"] or dados["ate"]:
        return []
    site = site_do_request(request)
    config = site.configuracao
    home = config.titulo_home if config else ""
    introducao = config.introducao_home if config else ""
    definidos = config.paginas_funcionais if config else {}
    secoes = [
        ("home", "Início", {"titulo": home or "Início", "introducao": introducao, "seo_titulo": site.nome}),
        ("publicacoes", "Publicações", definidos.get("publicacoes", {})),
        ("indexador", "Indexador", definidos.get("indexador", {})),
        ("autores", "Autores", {}), ("categorias", "Categorias", {}), ("tags", "Tags", {}),
    ]
    for ativo, rota, rotulo, chave in (
        (settings.OWNPAPER_CONTATO_ATIVO, "contato", "Contato", "contato"),
        (settings.OWNPAPER_NEWSLETTER_ATIVA, "newsletter", "Newsletter", "newsletter"),
        (settings.OWNPAPER_QUIZ_ATIVO, "quiz_estudo", "Quiz de estudo", "quiz"),
        (settings.OWNPAPER_SUBMISSOES_ATIVAS, "submissao_enviar", "Enviar proposta", "submissoes"),
    ):
        if ativo:
            secoes.append((rota, rotulo, definidos.get(chave, {})))
    if config and config.apoio_ativo:
        secoes.append(("apoio", "Apoio", {"introducao": config.apoio_texto}))

    termo = dados["q"].casefold()
    resultados = []
    for rota, rotulo, configuracao in secoes:
        titulo = configuracao.get("titulo") or rotulo
        textos = [rotulo, titulo, *(configuracao.get(campo, "") for campo in ("introducao", "seo_titulo", "seo_descricao"))]
        if any(termo in strip_tags(texto).casefold() for texto in textos):
            resultados.append({"rotulo": "Seções do site", "nome": titulo, "instante": None, "url": reverse("editorial:" + rota)})
    return resultados


def _pesquisar(fontes, dados, request):
    itens = []
    for chave, fonte in fontes.items():
        if dados["tipo"] and dados["tipo"] != chave:
            continue
        for registro in _pesquisar_fonte(fonte, dados, request.user):
            itens.append({
                "rotulo": fonte.rotulo,
                "nome": _campo(registro, fonte.titulo) or fonte.rotulo,
                "instante": getattr(registro, fonte.data) if fonte.data else None,
                "url": reverse(fonte.rota, args=[registro.pk]) if fonte.rota else registro.get_absolute_url(),
            })
    if dados["tipo"] in ("", "site"):
        itens.extend(_secoes(request, dados))
    return sorted(itens, key=lambda item: (item["instante"] is not None, item["instante"]), reverse=True)


@painel_required
@require_safe
def busca(request):
    fontes = _fontes(request.user)
    form = BuscaAdminForm(request.GET, fontes=fontes)
    executada = form.is_valid() and any(form.cleaned_data.values())
    resultados = _pesquisar(fontes, form.cleaned_data, request) if executada else []
    return render(request, "editorial/busca_painel.html", {
        "form": form, "executada": executada, "pagina": pagina_de(request, resultados),
    })
