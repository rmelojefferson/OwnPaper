from django.db.models import Exists, OuterRef, Q
from django.db.models.functions import Coalesce, TruncDate

from .models import Autor, Coautoria, VersaoPublicacao


def autores_com_termo(termo):
    termo = termo.lstrip("@")
    por_nome = Q(identificacao_publica__in=[Autor.Identificacao.NOME, Autor.Identificacao.AMBOS]) & (
        Q(nome_exibicao__icontains=termo)
        | Q(nome_exibicao="", nome_completo__icontains=termo)
    )
    por_username = Q(
        identificacao_publica__in=[Autor.Identificacao.USERNAME, Autor.Identificacao.AMBOS],
        usuario__username__icontains=termo,
    )
    return Autor.objects.filter(por_nome | por_username | Q(slug__icontains=termo) | Q(orcid__icontains=termo))


def _em_autores(termo):
    autores = autores_com_termo(termo)
    coautoria = Coautoria.objects.filter(
        versao_id=OuterRef("versao_publica_id"), autor__in=autores, estado=Coautoria.Estado.CONFIRMADA,
    )
    return Q(versao_publica__autor__in=autores) | Q(Exists(coautoria))


def publicacoes_com_termo(termo):
    tags = VersaoPublicacao.tags.through.objects.filter(
        versaopublicacao_id=OuterRef("versao_publica_id"), tag__nome__icontains=termo,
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
        | Q(Exists(tags))
        | _em_autores(termo)
    )


def termos_avancados(query):
    return [
        (
            indice,
            query.get(f"termo_{indice}", "").strip()[:250],
            "or" if query.get(f"operador_{indice}") == "or" else "and",
        )
        for indice in range(1, 6)
    ]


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
        publicacoes = publicacoes.filter(_em_autores(dados["autor"]))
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
    return publicacoes.distinct()
