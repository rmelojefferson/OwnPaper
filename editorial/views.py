from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.db.models import CharField, Count, OuterRef, Q, Subquery, Value
from django.db.models.functions import Concat
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from . import apoio as doacoes
from . import busca, home as pagina_inicial, interacoes
from . import publicacao as fluxo
from .autoria import creditos_autoria
from .complementos import ComplementoFormSet, renderizar
from .contas import painel_required
from .forms import (
    AcaoEditorialForm,
    AgendamentoForm,
    AtribuicaoForm,
    AutoriaForm,
    BuscaForm,
    BuscaPublicaForm,
    ComentarioRevisaoForm,
    DecisaoForm,
    PublicacaoForm,
    ResolverComentarioForm,
)
from .midias import _responder_arquivo, midias_no_texto
from .html import sanitizar_html
from .idiomas import IdiomasFormSet, selecionar_idioma
from .limites import limitar_exportacao_publica
from .paginacao import pagina_de
from .privacidade import registrar_visita
from .models import Autor, Categoria, Coautoria, ComentarioRevisao, Publicacao, RegistroIndexador, Revisao, Tag, VisitaPublica
from .seo import INSTRUCOES_CAMPO
from .siteconfig import pagina_funcional, site_do_request
from .permissoes import GRUPO_AUTOR, GRUPO_REVISOR, contas_da_autoria, pode_editar, pode_publicar, publicacoes_visiveis, tem_papel

Estado = Publicacao.Estado
NO_AR = Q(versao_publica__isnull=False)


@painel_required
@require_safe
def painel(request):
    publicacoes = publicacoes_visiveis(request.user)
    numeros = publicacoes.aggregate(
        rascunhos=Count("pk", filter=Q(estado=Estado.RASCUNHO), distinct=True),
        revisao=Count("pk", filter=Q(estado=Estado.EM_REVISAO), distinct=True),
        agendadas=Count("pk", filter=Q(estado=Estado.AGENDADA), distinct=True),
        no_ar=Count("pk", filter=NO_AR, distinct=True),
    )
    return render(request, "editorial/painel.html", {
        "numeros": numeros,
        "publicacoes": publicacoes[:8],
        "pode_criar": tem_papel(request.user, GRUPO_AUTOR),
    })


@painel_required
@require_safe
def publicacoes_painel(request):
    publicacoes = publicacoes_visiveis(request.user)
    form = BuscaForm(request.GET)
    if form.is_valid():
        if termo := form.cleaned_data["q"]:
            publicacoes = publicacoes.filter(versao_atual__titulo__icontains=termo)
        if estado := form.cleaned_data["estado"]:
            publicacoes = publicacoes.filter(NO_AR if estado == BuscaForm.NO_AR else Q(estado=estado))
    return render(request, "editorial/lista_painel.html", {
        "pagina": pagina_de(request, publicacoes),
        "form": form,
        "pode_criar": tem_papel(request.user, GRUPO_AUTOR),
    })


@painel_required
@require_http_methods(["GET", "POST"])
def editar_publicacao(request, pk=None):
    publicacao = None
    if pk is not None:
        publicacao = get_object_or_404(publicacoes_visiveis(request.user), pk=pk)
        if not pode_editar(request.user, publicacao):
            raise PermissionDenied
    elif not tem_papel(request.user, GRUPO_AUTOR):
        raise PermissionDenied

    form = PublicacaoForm(request.POST or None, publicacao=publicacao, usuario=request.user)
    existentes = publicacao.versao_atual.complementos if publicacao else []
    iniciais = [{**item, "marcadores": ", ".join(item["marcadores"])} for item in existentes]
    vinculados = request.POST if "complementos-TOTAL_FORMS" in request.POST else None
    complementos = ComplementoFormSet(vinculados, initial=iniciais, prefix="complementos")
    idiomas_ok = None
    idiomas_atuais = publicacao.versao_atual.idiomas if publicacao else []
    dados_idiomas = request.POST if "idiomas-TOTAL_FORMS" in request.POST else None
    idiomas = IdiomasFormSet(dados_idiomas, initial=idiomas_atuais, prefix="idiomas")
    if request.method == "POST":
        idiomas_ok = dados_idiomas is None or idiomas.is_valid()
    if request.method == "POST" and form.is_valid() and idiomas_ok and (vinculados is None or complementos.is_valid()):
        registros = complementos.registros() if vinculados is not None else existentes
        try:
            traducoes = idiomas.registros() if dados_idiomas is not None else idiomas_atuais
            extras = {item["codigo"]: item.get("complementos") for item in idiomas_atuais}
            for item in traducoes:
                if extras.get(item["codigo"]):
                    item.setdefault("complementos", extras[item["codigo"]])
            salva = fluxo.salvar_versao(
                request.user, form, publicacao_id=pk, complementos=registros, idiomas=traducoes,
            )
        except ValidationError as erro:
            form.add_error(None, erro)
        except IntegrityError:
            if pk is not None or not Publicacao.objects.filter(slug=form.cleaned_data["slug"]).exists():
                raise
            form.add_error("slug", "Este endereço já está em uso.")
        else:
            messages.success(request, "Rascunho salvo.")
            return redirect("editorial:detalhe_painel", pk=salva.pk)
    return render(request, "editorial/editar_publicacao.html", {
        "publicacao": publicacao, "form": form, "complemento_forms": complementos, "idioma_forms": idiomas,
        "proposta": getattr(publicacao, "submissao", None),
        "campos_sugestao_seo": INSTRUCOES_CAMPO.keys() if settings.OWNPAPER_SEO_OLLAMA_URL else (),
    })


def _acoes(request, publicacao):
    user = request.user
    versao = publicacao.versao_atual
    editavel = pode_editar(user, publicacao)
    acoes = {}
    if publicacao.versao_publica_id != versao.pk and fluxo.autorias_da_conta(user.pk).filter(
        versao=versao, estado=Coautoria.Estado.PENDENTE,
    ).exists():
        acoes["autoria"] = (AutoriaForm, "Responder à atribuição de autoria")
    if editavel and publicacao.estado == Estado.RASCUNHO:
        acoes["enviar"] = (AcaoEditorialForm, "Enviar para revisão")
    if (
        (user.is_superuser or publicacao.responsavel_id == user.pk)
        and ComentarioRevisao.objects.filter(versao__publicacao=publicacao, resolvido_em__isnull=True).exists()
    ):
        acoes["resolver_comentario"] = (ResolverComentarioForm, "Marcar comentário resolvido")
    if publicacao.estado == Estado.EM_REVISAO:
        atribuida = tem_papel(user, GRUPO_REVISOR) and versao.revisoes.filter(revisor=user).exists()
        if user.is_superuser or atribuida:
            acoes["comentar_revisao"] = (ComentarioRevisaoForm, "Comentar a revisão")
        if user.is_superuser:
            acoes["atribuir"] = (AtribuicaoForm, "Atribuir revisores")
        if tem_papel(user, GRUPO_REVISOR) and user.pk not in contas_da_autoria(publicacao) and versao.revisoes.filter(
            revisor=user, decisao=Revisao.Decisao.PENDENTE,
        ).exists():
            acoes["decidir"] = (DecisaoForm, "Registrar decisão")
    if pode_publicar(user, publicacao) and publicacao.estado in {
        Estado.APROVADA, Estado.RASCUNHO, Estado.AGENDADA,
    }:
        acoes["publicar"] = (AcaoEditorialForm, "Publicar agora")
        acoes["agendar"] = (AgendamentoForm, "Agendar publicação")
    if user.is_superuser and publicacao.versao_publica_id:
        acoes["despublicar"] = (AcaoEditorialForm, "Retirar do ar")
    return acoes


def _aplicar_acao(acao, user, publicacao, dados):
    identidade = (user, publicacao.pk, dados["versao"])
    if acao == "comentar_revisao":
        fluxo.comentar_revisao(*identidade, dados)
    elif acao == "resolver_comentario":
        fluxo.resolver_comentario(*identidade, dados["comentario"].pk)
    elif acao == "autoria":
        fluxo.responder_autoria(*identidade, dados["decisao"])
    elif acao == "enviar":
        fluxo.enviar_revisao(*identidade)
    elif acao == "atribuir":
        fluxo.atribuir_revisores(*identidade, dados["revisores"], aleatorios=dados["aleatorios"])
    elif acao == "decidir":
        fluxo.concluir_revisao(*identidade, dados["decisao"], dados["observacoes"])
    elif acao in {"publicar", "agendar"}:
        fluxo.publicar(*identidade, quando=dados.get("quando"))
    elif acao == "despublicar":
        fluxo.despublicar(*identidade)


@painel_required
@require_http_methods(["GET", "POST"])
def detalhe_painel(request, pk):
    publicacao = get_object_or_404(publicacoes_visiveis(request.user), pk=pk)
    versao = publicacao.versao_atual
    acoes = _acoes(request, publicacao)
    escolhida = request.POST.get("acao")
    if request.method == "POST" and escolhida not in acoes:
        raise PermissionDenied

    formularios = []
    for nome, (classe, rotulo) in acoes.items():
        kwargs = {"initial": {"versao": versao.pk}}
        if nome == "atribuir":
            kwargs["autoria"] = contas_da_autoria(publicacao)
        if nome == "resolver_comentario":
            kwargs["publicacao_id"] = publicacao.pk
        form = classe(request.POST if nome == escolhida else None, **kwargs)
        if nome == escolhida and form.is_valid():
            try:
                _aplicar_acao(nome, request.user, publicacao, form.cleaned_data)
            except ValidationError as erro:
                form.add_error(None, erro)
            else:
                messages.success(request, "Ação registrada.")
                return redirect("editorial:detalhe_painel", pk=pk)
        formularios.append((nome, rotulo, form))

    return render(request, "editorial/detalhe_painel.html", {
        "publicacao": publicacao,
        "versao": versao,
        **renderizar(versao.corpo, versao.complementos, resumo=versao.resumo,
                     midias=midias_no_texto(versao.anexos.all(), publica=False)),
        "pode_editar": pode_editar(request.user, publicacao),
        "acoes": formularios,
        "revisoes": versao.revisoes.select_related("revisor"),
        "autorias": versao.coautorias.select_related("autor", "autor__usuario"),
        "comentarios_revisao": ComentarioRevisao.objects.filter(
            versao__publicacao=publicacao,
        ).select_related("revisor", "versao")[:50],
        "eventos": publicacao.eventos.select_related("usuario", "versao")[:50],
    })


def publicacoes_publicas(*, com_metricas=False):
    publicacoes = Publicacao.objects.filter(versao_publica__isnull=False).select_related(
        "versao_publica", "versao_publica__autor", "versao_publica__autor__usuario",
        "versao_publica__autor__foto", "versao_publica__autor__leitor", "versao_publica__categoria", "versao_publica__imagem_capa",
        "submissao",
    ).prefetch_related(
        "versao_publica__coautorias__autor__usuario", "versao_publica__coautorias__autor__foto",
        "versao_publica__coautorias__autor__leitor", "versao_publica__anexos",
    ).order_by("-publicada_em", "-pk")
    if com_metricas and settings.OWNPAPER_ANALYTICS_ATIVO:
        endereco = Concat(Value("/publicacoes/"), OuterRef("slug"), Value("/"), output_field=CharField())
        visitas = VisitaPublica.objects.filter(caminho=endereco).order_by().values("caminho").annotate(total=Count("pk"))
        publicacoes = publicacoes.annotate(total_visualizacoes=Subquery(visitas.values("total")))
    return publicacoes


@require_safe
def home(request):
    config = site_do_request(request).configuracao
    publicadas = publicacoes_publicas(com_metricas=True)
    secoes = pagina_inicial.contexto(request, config, publicadas)
    tem_publicacoes = bool(secoes["publicacoes"] or secoes["carrossel"] or secoes["destaques"]) or publicadas.exists()
    return render(request, "editorial/home.html", {
        **secoes,
        "tem_publicacoes": tem_publicacoes,
        "total_indexador": RegistroIndexador.objects.filter(ativo=True).count() if not tem_publicacoes else 0,
    })


@require_safe
def lista_publica(request):
    return render(request, "editorial/lista_publica.html", {
        "titulo": "Publicações",
        "pagina_funcional": pagina_funcional(request, "publicacoes"),
        "pagina": pagina_de(request, publicacoes_publicas(com_metricas=True), tamanho=10),
    })


@never_cache
@require_safe
def publicacao_publica(request, slug):
    publicacao = get_object_or_404(publicacoes_publicas(com_metricas=True), slug=slug)
    if registrar_visita(request, request.path_info):
        publicacao.total_visualizacoes = VisitaPublica.objects.filter(caminho=request.path_info).count()
    versao, opcoes_idioma = selecionar_idioma(publicacao.versao_publica, request.GET.get("idioma"))
    base = settings.PUBLIC_BASE_URL + publicacao.get_absolute_url()
    canonical = base if opcoes_idioma["idioma_atual"] == "pt-br" else f'{base}?idioma={opcoes_idioma["idioma_atual"]}'
    criterios = Q(versao_publica__tags__in=versao.tags.all())
    if versao.categoria_id:
        criterios |= Q(versao_publica__categoria_id=versao.categoria_id)
    relacionadas = publicacoes_publicas(com_metricas=True).filter(criterios).exclude(pk=publicacao.pk).distinct()[:3]
    return render(request, "editorial/publicacao.html", {
        **opcoes_idioma, "canonical": canonical, "url_base_publicacao": base,
        "publicacao": publicacao,
        "versao": versao,
        "creditos_autoria": creditos_autoria(publicacao, versao),
        "relacionadas": relacionadas,
        **interacoes.contexto(request, publicacao),
        **renderizar(versao.corpo, versao.complementos, resumo=versao.resumo,
                     midias=midias_no_texto(versao.anexos.all())),
    })


@require_safe
def busca_publica(request):
    form = BuscaPublicaForm(request.GET)
    termos = busca.termos_avancados(request.GET)
    avancada = any(termo for _, termo, _ in termos)
    publicacoes = publicacoes_publicas()
    exportacao = request.GET.get("export")
    if exportacao == "csv_all" or (exportacao == "csv" and form.is_valid()):
        bloqueio = limitar_exportacao_publica(request, "exportacao_csv", 10)
        if bloqueio is not None:
            return bloqueio
        dados, argumentos = ({}, ()) if exportacao == "csv_all" else (form.cleaned_data, termos)
        resultados = busca.filtrar(publicacoes, dados, argumentos).prefetch_related("versao_publica__tags")
        return busca.exportar_publicacoes(resultados)
    form.preparar_filtros(
        categorias=busca.itens_publicados(publicacoes, "categoria"),
        autores=busca.itens_publicados(publicacoes, "autor"),
        tags=busca.itens_publicados(publicacoes, "tag"),
    )
    valida = form.is_valid()
    executada = valida and (avancada or any(form.cleaned_data.values()))
    resultados = busca.filtrar(publicacoes, form.cleaned_data, termos) if valida else publicacoes.none()
    return render(request, "editorial/busca_publica.html", {
        "pagina": pagina_de(request, resultados),
        "form": form,
        "termos": termos,
        "avancada": avancada or request.GET.get("avancada") == "1",
        "consulta_publica": form.cleaned_data.get("q", ""),
        "executada": executada,
    })


@require_safe
def autor_publico(request, slug):
    perfis = busca.perfis_publicos(publicacoes_publicas()).select_related("usuario", "foto", "leitor")
    autor = get_object_or_404(perfis, slug=slug)
    return render(request, "editorial/autor_publico.html", {
        "autor": autor,
        "pagina": pagina_de(request, publicacoes_publicas(com_metricas=True).filter(
            Q(versao_publica__autor=autor)
            | Q(versao_publica__coautorias__autor=autor, versao_publica__coautorias__estado=Coautoria.Estado.CONFIRMADA),
        ).distinct()),
    })


_TAXONOMIAS = {
    "categoria": (Categoria, "Categorias", "categoria"),
    "tag": (Tag, "Tags", "tags"),
    "autor": (Autor, "Autores", "autor"),
}


@require_safe
def lista_pessoas_taxonomias(request, tipo):
    _, titulo, _ = _TAXONOMIAS[tipo]
    publicacoes = publicacoes_publicas()
    itens = busca.itens_publicados(publicacoes, tipo)
    if tipo == "autor":
        itens = itens.filter(pk__in=busca.perfis_publicos(publicacoes).values("pk"))
    return render(request, "editorial/lista_itens.html", {
        "titulo": titulo, "tipo": tipo, "pagina": pagina_de(request, itens),
    })


@require_safe
def taxonomia_publica(request, slug, tipo):
    modelo, _, campo = _TAXONOMIAS[tipo]
    if modelo is Autor:
        raise Http404
    objeto = get_object_or_404(modelo, slug=slug, situacao=modelo.Situacao.APROVADA)
    return render(request, "editorial/lista_publica.html", {
        "titulo": objeto.nome,
        "descricao": objeto.descricao,
        "pagina": pagina_de(request, publicacoes_publicas(com_metricas=True).filter(**{f"versao_publica__{campo}": objeto})),
    })


@require_safe
def apoio(request):
    config = site_do_request(request).configuracao
    if not config or not config.apoio_ativo:
        return redirect("editorial:home")
    return render(request, "editorial/apoio.html", {
        "texto": sanitizar_html(config.apoio_texto), "servicos": doacoes.servicos(config), "pix": doacoes.pix(config),
    })


@require_safe
def apoio_pix_qr(request):
    config = site_do_request(request).configuracao
    if not config or not config.apoio_ativo:
        raise Http404
    pix = doacoes.pix(config)
    if pix.get("imagem"):
        resposta = _responder_arquivo(request, pix["imagem"])
    elif pix.get("codigo_legado"):
        resposta = HttpResponse(doacoes.imagem_pix(pix["codigo_legado"]), content_type="image/png")
    else:
        raise Http404
    resposta.headers["Cache-Control"] = "no-store"
    return resposta
