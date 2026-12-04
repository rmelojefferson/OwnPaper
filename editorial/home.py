from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.db.models.functions import Coalesce, TruncDate
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from .auditoria import registrar
from .contas import painel_required
from .models import ArquivoMidia, ConfiguracaoSite, DestaqueHome, Publicacao
from .paginacao import pagina_de

Tipo = DestaqueHome.Tipo
SECOES = (
    (Tipo.CARROSSEL, "Carrossel", "home_carrossel_quantidade"),
    (Tipo.DESTAQUE, "Destaques", "home_destaques_quantidade"),
)


class HomeForm(forms.ModelForm):
    home_quantidade = forms.IntegerField(label="Publicações por página", min_value=1, max_value=36)
    home_carrossel_quantidade = forms.IntegerField(label="Itens no carrossel", min_value=1, max_value=30)
    home_destaques_quantidade = forms.IntegerField(label="Itens nos destaques", min_value=1, max_value=60)
    home_carrossel_intervalo = forms.IntegerField(label="Segundos entre slides", min_value=0, max_value=60,
                                                 help_text="Use 0 para desativar a reprodução automática.")

    class Meta:
        model = ConfiguracaoSite
        fields = (
            "titulo_home", "home_carrossel", "home_carrossel_titulo", "home_carrossel_quantidade", "home_carrossel_intervalo",
            "home_destaques", "home_destaques_titulo", "home_destaques_quantidade",
            "home_recentes", "home_recentes_titulo", "home_quantidade",
        )
        labels = {"titulo_home": "Título da página inicial"}


class PublicacaoHomeChoice(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        if obj.versao_publica_id:
            return obj.versao_publica.titulo
        titulo = obj.versao_atual.titulo if obj.versao_atual_id else obj.slug
        return f"{titulo} (fora do ar)"


class ItemHomeForm(forms.Form):
    publicacao = PublicacaoHomeChoice(label="Publicação", queryset=Publicacao.objects.none(), required=False,
                                      empty_label="Deixar vazio")
    imagem = forms.ModelChoiceField(label="Imagem alternativa", queryset=ArquivoMidia.objects.none(), required=False,
                                   empty_label="Usar a capa da publicação")

    def __init__(self, *args, tipo, publicacoes, opcoes, midias, imagens, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["publicacao"].queryset = publicacoes
        self.fields["publicacao"].choices = opcoes
        if tipo == Tipo.CARROSSEL:
            self.fields["imagem"].queryset = midias
            self.fields["imagem"].choices = imagens
        else:
            del self.fields["imagem"]

    def clean(self):
        dados = super().clean()
        if dados.get("imagem") and not dados.get("publicacao"):
            self.add_error("publicacao", "Selecione a publicação desta imagem.")
        return dados


def _grupos(form, config, itens, dados):
    midias = ArquivoMidia.objects.filter(
        tipo=ArquivoMidia.Tipo.IMAGEM, situacao=ArquivoMidia.Situacao.APROVADA, confidencial=False,
    )
    imagens = [("", "Usar a capa da publicação"), *((str(item.pk), item.titulo) for item in midias)]
    grupos = []
    for tipo, titulo, campo in SECOES:
        por_posicao = {
            item.ordem: {"publicacao": item.publicacao_id, "imagem": item.imagem_id}
            for item in itens if item.tipo == tipo
        }
        legadas = [item["publicacao"] for item in por_posicao.values()]
        publicacoes = Publicacao.objects.filter(Q(versao_publica__isnull=False) | Q(pk__in=legadas)).select_related(
            "versao_publica", "versao_atual",
        ).order_by("versao_publica__titulo", "slug")
        rotulo = ItemHomeForm.base_fields["publicacao"].label_from_instance
        opcoes = [("", "Deixar vazio"), *((item.pk, rotulo(item)) for item in publicacoes)]
        argumentos = {"tipo": tipo, "publicacoes": publicacoes, "opcoes": opcoes, "midias": midias, "imagens": imagens}
        quantidade = form.cleaned_data.get(campo, getattr(config, campo)) if form.is_bound else getattr(config, campo)
        quantidade = min(max(quantidade, 1), form.fields[campo].max_value)
        grupos.append({
            "tipo": tipo, "titulo": titulo, "quantidade": form[campo],
            "itens": [ItemHomeForm(dados, prefix=f"{tipo}-{posicao}", initial=por_posicao.get(posicao), **argumentos)
                      for posicao in range(quantidade)],
            "modelo": ItemHomeForm(prefix=f"{tipo}-__prefix__", **argumentos),
        })
    return grupos


def _validar_itens(grupos):
    valido = True
    for grupo in grupos:
        vistos = set()
        for item in grupo["itens"]:
            if not item.is_valid():
                valido = False
                continue
            publicacao = item.cleaned_data["publicacao"]
            if publicacao:
                if publicacao.pk in vistos:
                    item.add_error("publicacao", "Use esta publicação uma única vez nesta seção.")
                    valido = False
                vistos.add(publicacao.pk)
    return valido


def _salvar_itens(config, grupos):
    for grupo in grupos:
        escolhidas = []
        for posicao, item in enumerate(grupo["itens"]):
            publicacao = item.cleaned_data["publicacao"]
            if publicacao:
                escolhidas.append(publicacao.pk)
                config.itens_home.update_or_create(
                    tipo=grupo["tipo"], publicacao=publicacao,
                    defaults={"ordem": posicao, "imagem": item.cleaned_data.get("imagem")},
                )
        config.itens_home.filter(tipo=grupo["tipo"]).exclude(publicacao_id__in=escolhidas).delete()


@painel_required
@require_http_methods(["GET", "POST"])
def editar(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    dados = request.POST if request.method == "POST" else None
    with transaction.atomic():
        existente = ConfiguracaoSite.objects.select_for_update().filter(pk=1).first()
        configuracao = existente or ConfiguracaoSite(pk=1)
        form = HomeForm(dados, instance=configuracao)
        valido = form.is_valid()
        grupos = _grupos(form, configuracao, list(existente.itens_home.all()) if existente else [], dados)
        if dados is not None and _validar_itens(grupos) and valido:
            try:
                with transaction.atomic():
                    if existente:
                        configuracao.save(update_fields=form.Meta.fields)
                    else:
                        configuracao.save(force_insert=True)
                    _salvar_itens(configuracao, grupos)
                    registrar("home_configuracao_atualizada", usuario=request.user, alvo=configuracao)
            except IntegrityError:
                form.add_error(None, "A configuração mudou durante a edição. Atualize a página e tente novamente.")
            else:
                messages.success(request, "Página inicial atualizada.")
                return redirect("editorial:config_home")
    return render(request, "editorial/configuracao_home.html", {"form": form, "grupos": grupos})


def contexto(request, config, publicadas):
    carrossel, destaques = [], []
    pagina = None
    if config and (config.home_carrossel or config.home_destaques):
        selecao = Q(pk__in=[])
        if config.home_carrossel:
            selecao |= Q(tipo=Tipo.CARROSSEL, ordem__lt=config.home_carrossel_quantidade)
        if config.home_destaques:
            selecao |= Q(tipo=Tipo.DESTAQUE, ordem__lt=config.home_destaques_quantidade)
        itens = list(config.itens_home.filter(selecao, publicacao__versao_publica__isnull=False).select_related("imagem"))
        publicacoes = {item.pk: item for item in publicadas.filter(pk__in=[item.publicacao_id for item in itens])}
        for item in itens:
            publicacao = publicacoes.get(item.publicacao_id)
            if publicacao is None:
                continue
            if item.tipo == Tipo.CARROSSEL:
                imagem = item.imagem or publicacao.versao_publica.imagem_capa
                carrossel.append({"publicacao": publicacao, "imagem": imagem})
            else:
                destaques.append(publicacao)
    if config is None or config.home_recentes:
        recentes = publicadas.exclude(pk__in=[item.pk for item in destaques]).alias(
            data_exibida=Coalesce("versao_publica__data_editorial", TruncDate("publicada_em")),
        ).order_by(F("data_exibida").desc(nulls_last=True), F("publicada_em").desc(nulls_last=True), "-pk")
        pagina = pagina_de(request, recentes, tamanho=max(1, config.home_quantidade) if config else 12)
    return {
        "carrossel": carrossel, "destaques": destaques,
        "publicacoes": pagina.object_list if pagina else (), "pagina_home": pagina,
    }
