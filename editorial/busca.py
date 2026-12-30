from django.conf import settings
from django.db.models import Exists, OuterRef, Q
from django.db.models.functions import Coalesce, Lower, TruncDate
from django.urls import reverse
from django.utils.html import strip_tags

from .autoria import creditos_autoria
from .exportacoes import resposta_csv
from .models import Autor, Categoria, Coautoria, CoautoriaSubmissao, Tag, VersaoPublicacao


ORDENACOES = {
    "recentes": ("-data_exibida", "-publicada_em", "-pk"),
    "antigos": ("data_exibida", "publicada_em", "pk"),
    "titulo_az": (Lower("versao_publica__titulo").asc(), "pk"),
    "titulo_za": (Lower("versao_publica__titulo").desc(), "pk"),
}


def itens_publicados(publicacoes, tipo):
    if tipo == "autor":
        autores = publicacoes.order_by().values("versao_publica__autor_id")
        coautores = Coautoria.objects.filter(
            versao_id__in=publicacoes.order_by().values("versao_publica_id"),
            estado=Coautoria.Estado.CONFIRMADA,
        ).values("autor_id")
        return Autor.objects.filter(Q(pk__in=autores) | Q(pk__in=coautores)).select_related("usuario", "foto", "leitor")
    modelo, relacao = {"categoria": (Categoria, "categoria"), "tag": (Tag, "tags")}[tipo]
    ids = publicacoes.order_by().values(f"versao_publica__{relacao}__pk")
    return modelo.objects.filter(pk__in=ids, situacao=modelo.Situacao.APROVADA)


def perfis_publicos(publicacoes):
    assinaturas = itens_publicados(publicacoes, "autor").values("pk")
    return Autor.objects.filter(Q(leitor__isnull=True) | Q(pk__in=assinaturas, ficha_liberada=True, ficha_publicada_em__isnull=False))


def autores_com_termo(termo, *, publico=True):
    termo = termo.lstrip("@")
    por_nome = Q(identificacao_publica__in=[Autor.Identificacao.NOME, Autor.Identificacao.AMBOS]) & (
        Q(nome_exibicao__icontains=termo)
        | Q(nome_exibicao="", nome_completo__icontains=termo)
    )
    por_username = Q(identificacao_publica__in=[Autor.Identificacao.USERNAME, Autor.Identificacao.AMBOS]) & (
        Q(usuario__username__icontains=termo) | Q(leitor__nome_usuario__icontains=termo)
    )
    if publico:
        por_orcid = Q(leitor__isnull=True, exibir_orcid=True, orcid__icontains=termo) | (
            Q(leitor__exibir_orcid=True)
            & (Q(leitor__orcid__icontains=termo) | Q(leitor__orcid="", orcid__icontains=termo))
        )
    else:
        por_orcid = Q(orcid__icontains=termo) | Q(leitor__orcid__icontains=termo)
    return Autor.objects.filter(por_nome | por_username | Q(slug__icontains=termo) | por_orcid)


def _em_autores(autores):
    coautoria = Coautoria.objects.filter(
        versao_id=OuterRef("versao_publica_id"), autor__in=autores, estado=Coautoria.Estado.CONFIRMADA,
    )
    return Q(versao_publica__autor__in=autores) | Q(Exists(coautoria))


def publicacoes_com_termo(termo):
    tags = VersaoPublicacao.tags.through.objects.filter(
        versaopublicacao_id=OuterRef("versao_publica_id"), tag__nome__icontains=termo,
    )
    orcid_coautores = CoautoriaSubmissao.objects.filter(
        submissao__publicacao_id=OuterRef("pk"), submissao__orcid_coautores_obrigatorio=True,
        estado=Coautoria.Estado.CONFIRMADA, leitor__isnull=False, orcid__icontains=termo,
    )
    return (
        Q(versao_publica__titulo__icontains=termo)
        | Q(versao_publica__subtitulo__icontains=termo)
        | Q(versao_publica__palavras_chave__icontains=termo)
        | Q(versao_publica__resumo__icontains=termo)
        | Q(versao_publica__corpo__icontains=termo)
        | Q(versao_publica__idiomas__icontains=termo)
        | Q(versao_publica__complementos__icontains=termo)
        | Q(versao_publica__categoria__nome__icontains=termo)
        | Q(submissao__orcid_publicacao_obrigatorio=True, submissao__leitor__isnull=False, submissao__orcid__icontains=termo)
        | Q(Exists(orcid_coautores))
        | Q(Exists(tags))
        | _em_autores(autores_com_termo(termo))
    )


def termos_avancados(query):
    termos = []
    for indice in range(1, 6):
        termo = query.get(f"termo_{indice}", "").strip()[:250]
        operador = "or" if query.get(f"operador_{indice}") == "or" else "and"
        termos.append((indice, "" if "\x00" in termo else termo, operador))
    return termos


def filtrar(publicacoes, dados, termos):
    filtro = None
    for _, termo, operador in termos:
        if not termo:
            continue
        condicao = publicacoes_com_termo(termo)
        if filtro is None:
            filtro = condicao
        elif operador == "or":
            filtro |= condicao
        else:
            filtro &= condicao
    if filtro is None and dados.get("q"):
        filtro = publicacoes_com_termo(dados["q"])

    if filtro is not None:
        publicacoes = publicacoes.filter(filtro)
    if dados.get("autor"):
        autores = Autor.objects.filter(slug=dados["autor"])
        if not autores.exists():
            autores = autores_com_termo(dados["autor"])
        publicacoes = publicacoes.filter(_em_autores(autores))
    if dados.get("categoria"):
        publicacoes = publicacoes.filter(versao_publica__categoria__slug=dados["categoria"])
    if dados.get("tag"):
        publicacoes = publicacoes.filter(versao_publica__tags__slug=dados["tag"])
    publicacoes = publicacoes.alias(
        data_exibida=Coalesce("versao_publica__data_editorial", TruncDate("publicada_em")),
    )
    inicio, fim = dados.get("data_de"), dados.get("data_ate")
    if inicio and fim:
        inicio, fim = sorted((inicio, fim))
    if inicio:
        publicacoes = publicacoes.filter(data_exibida__gte=inicio)
    if fim:
        publicacoes = publicacoes.filter(data_exibida__lte=fim)
    return publicacoes.distinct().order_by(*ORDENACOES.get(dados.get("ordem"), ORDENACOES["recentes"]))


COLUNAS_CSV = (
    "Título", "Data de publicação", "Data de atualização", "Categoria", "Autores (nome completo)",
    "Autores (ORCID)", "Tags", "Palavras-chave", "URL", "URL PDF", "Resumo",
)


def exportar_publicacoes(publicacoes):
    def linhas():
        for publicacao in publicacoes.iterator(chunk_size=250):
            versao = publicacao.versao_publica
            creditos = creditos_autoria(publicacao, versao)
            categoria = versao.categoria
            yield (
                versao.titulo, publicacao.data_exibida.strftime("%d/%m/%Y") if publicacao.data_exibida else "",
                versao.criada_em.strftime("%d/%m/%Y"),
                categoria.nome if categoria and categoria.situacao == Categoria.Situacao.APROVADA else "",
                "; ".join(item["autor"].assinatura_publica for item in creditos),
                "; ".join(item["orcid"] for item in creditos if item["orcid"]),
                "; ".join(tag.nome for tag in versao.tags.all() if tag.situacao == Tag.Situacao.APROVADA),
                versao.palavras_chave, settings.PUBLIC_BASE_URL + publicacao.get_absolute_url(),
                settings.PUBLIC_BASE_URL + reverse("editorial:publicacao_pdf", args=[publicacao.pk]) + "?idioma=pt-br",
                strip_tags(versao.resumo),
            )

    return resposta_csv("publicacoes.csv", COLUNAS_CSV, linhas())
