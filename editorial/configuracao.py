from urllib.parse import urlsplit

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_safe

from .auditoria import registrar
from .contas import painel_required
from .html import sanitizar_html
from .models import ConfiguracaoSite, ItemMenu, Redirecionamento
from .widgets import EditorTexto


class ConfiguracaoForm(forms.ModelForm):
    home_quantidade = forms.IntegerField(label="Publicações recentes na home", min_value=1, max_value=36)

    class Meta:
        model = ConfiguracaoSite
        fields = [
            "nome_site", "titulo_home", "introducao_home", "descricao_seo", "rodape",
            "home_quantidade", "modo_manutencao", "mensagem_manutencao",
            "apoio_ativo", "apoio_texto", "apoio_pix", "apoio_pagseguro",
            "apoio_bitcoin", "apoio_ethereum", "apoio_link",
        ]
        labels = {
            "nome_site": "Nome do site", "titulo_home": "Título da home",
            "introducao_home": "Introdução da home", "descricao_seo": "Descrição para buscadores",
            "rodape": "Rodapé", "modo_manutencao": "Colocar o site público em manutenção",
            "mensagem_manutencao": "Mensagem de manutenção",
            "apoio_ativo": "Exibir página de apoio", "apoio_texto": "Texto da página de apoio",
            "apoio_pix": "Chave Pix pública", "apoio_pagseguro": "Link do PagSeguro",
            "apoio_bitcoin": "Endereço Bitcoin", "apoio_ethereum": "Endereço Ethereum",
            "apoio_link": "Link adicional de apoio",
        }
        widgets = {
            "introducao_home": EditorTexto("Introdução da home", rows=5),
            "rodape": EditorTexto("Rodapé", rows=3),
            "apoio_texto": EditorTexto("Texto da página de apoio", rows=4),
        }

    def clean_nome_site(self):
        return " ".join(self.cleaned_data["nome_site"].split())

    def clean_introducao_home(self):
        return sanitizar_html(self.cleaned_data["introducao_home"])

    def clean_apoio_texto(self):
        return sanitizar_html(self.cleaned_data["apoio_texto"])

    def clean_apoio_pagseguro(self):
        url = self.cleaned_data["apoio_pagseguro"]
        return _endereco(url) if url else ""

    def clean_apoio_link(self):
        url = self.cleaned_data["apoio_link"]
        return _endereco(url) if url else ""

    def clean_rodape(self):
        return sanitizar_html(self.cleaned_data["rodape"])


def _endereco(valor):
    try:
        url = urlsplit(valor)
    except ValueError:
        raise ValidationError("Informe um endereço válido.") from None
    interno = valor.startswith("/") and url_has_allowed_host_and_scheme(valor, allowed_hosts=set())
    externo = url.scheme == "https" and url.hostname and not (url.username or url.password)
    if not (interno or externo) or any(ord(c) < 32 for c in valor) or "\\" in valor:
        raise ValidationError("Informe um endereço interno ou uma URL HTTPS.")
    return valor


class MenuForm(forms.ModelForm):
    class Meta:
        model = ItemMenu
        fields = ["rotulo", "destino", "pai", "ordem", "ativo"]
        labels = {"pai": "Grupo no menu"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["pai"].queryset = ItemMenu.objects.filter(pai__isnull=True).exclude(pk=self.instance.pk)

    def clean_destino(self):
        destino = self.cleaned_data["destino"]
        return _endereco(destino) if destino else ""

    def clean(self):
        dados = super().clean()
        pai = dados.get("pai")
        if pai and self.instance.pk and self.instance.subitens.exists():
            self.add_error("pai", "Mantenha este grupo no nível principal para preservar os subitens.")
        if pai and not dados.get("destino"):
            self.add_error("destino", "Informe o endereço deste subitem.")
        return dados


class RedirectForm(forms.ModelForm):
    class Meta:
        model = Redirecionamento
        fields = ["origem", "destino", "permanente"]

    def clean_origem(self):
        valor = _endereco(self.cleaned_data["origem"])
        url = urlsplit(valor)
        if url.scheme or url.query or url.fragment or not url.path.startswith("/"):
            raise ValidationError("Informe apenas o caminho da URL antiga.")
        if valor.startswith(("/admin/", "/account/", "/static/", "/leitor/")) or valor == "/":
            raise ValidationError("Este endereço está reservado.")
        return valor

    def clean_destino(self):
        return _endereco(self.cleaned_data["destino"])

    def clean(self):
        dados = super().clean()
        origem = dados.get("origem")
        if not origem or not dados.get("destino"):
            return dados
        destino = dados["destino"]
        vistos = {origem}
        regras = dict(Redirecionamento.objects.exclude(pk=self.instance.pk).values_list("origem", "destino"))
        while destino.startswith("/"):
            caminho = urlsplit(destino).path
            if caminho in vistos:
                self.add_error("destino", "O redirecionamento cria um ciclo.")
                break
            vistos.add(caminho)
            destino = regras.get(caminho, "")
        return dados


def _admin(user):
    if not user.is_superuser:
        raise PermissionDenied


@painel_required
@require_http_methods(["GET", "POST"])
def editar(request):
    _admin(request.user)
    atual = ConfiguracaoSite.objects.filter(pk=1).first() or ConfiguracaoSite(pk=1)
    form = ConfiguracaoForm(request.POST or None, instance=atual)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            config, _ = ConfiguracaoSite.objects.update_or_create(pk=1, defaults=form.cleaned_data)
            registrar("site_configuracao_atualizada", usuario=request.user, alvo=config)
        messages.success(request, "Configuração salva.")
        return redirect("editorial:configuracao")
    return render(request, "editorial/configuracao.html", {"form": form})


TIPOS = {
    "menu": (ItemMenu, MenuForm, "Menu do site"),
    "redirecionamentos": (Redirecionamento, RedirectForm, "Redirecionamentos"),
}


def _tipo(tipo):
    if tipo not in TIPOS:
        raise Http404
    return TIPOS[tipo]


@painel_required
@require_safe
def listar(request, tipo):
    _admin(request.user)
    modelo, _, titulo = _tipo(tipo)
    return render(request, "editorial/configuracao_lista.html", {
        "itens": modelo.objects.all(), "tipo": tipo, "titulo": titulo,
    })


@painel_required
@require_http_methods(["GET", "POST"])
def item(request, tipo, pk=None):
    _admin(request.user)
    modelo, classe, titulo = _tipo(tipo)
    atual = get_object_or_404(modelo, pk=pk) if pk is not None else None
    form = classe(request.POST or None, instance=atual)
    if request.method == "POST" and request.POST.get("acao") == "excluir":
        if atual is None:
            raise PermissionDenied
        with transaction.atomic():
            registrar(f"site_{tipo}_excluido", usuario=request.user, alvo=atual)
            atual.delete()
        messages.success(request, "Item excluído.")
        return redirect("editorial:config_lista", tipo=tipo)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                salvo = form.save()
                registrar(f"site_{tipo}_salvo", usuario=request.user, alvo=salvo)
        except IntegrityError:
            if tipo != "redirecionamentos" or not modelo.objects.filter(origem=form.cleaned_data["origem"]).exists():
                raise
            form.add_error("origem", "Já existe um redirecionamento para esta origem.")
        else:
            messages.success(request, "Item salvo.")
            return redirect("editorial:config_lista", tipo=tipo)
    return render(request, "editorial/configuracao_item.html", {
        "form": form, "tipo": tipo, "titulo": titulo, "item": atual,
    })
