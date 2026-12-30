from urllib.parse import urlsplit

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_safe

from config.color_palette import CORES_PREDEFINIDAS, COR_PRIMARIA_PADRAO, COR_SECUNDARIA_PADRAO, suggest_primary, suggest_secondary

from .apoio import SERVICOS
from .arquivos import validar_mascara
from .auditoria import registrar
from .contas import painel_required
from .html import sanitizar_html
from . import midias
from .models import ArquivoMidia, ConfiguracaoSite, ItemMenu, Redirecionamento, validar_cor_hex
from .siteconfig import site_do_request
from .widgets import EditorTexto


class ConfiguracaoForm(forms.ModelForm):
    arquivo_logo_adaptavel = forms.FileField(label="Enviar logo com cor automática", required=False,
                                            widget=forms.ClearableFileInput(attrs={"accept": "image/png,image/svg+xml"}))
    arquivo_logo_claro = forms.FileField(label="Enviar logo para tema claro", required=False,
                                        widget=forms.ClearableFileInput(attrs={"accept": "image/png,image/jpeg,image/webp,image/svg+xml"}))
    arquivo_logo_escuro = forms.FileField(label="Enviar logo para tema escuro", required=False,
                                         widget=forms.ClearableFileInput(attrs={"accept": "image/png,image/jpeg,image/webp,image/svg+xml"}))
    arquivo_apoio_pix_qr = forms.FileField(
        label="Imagem do QR Code Pix", required=False,
        help_text="Envie a imagem de um QR Code estático gerado no banco, vinculado à chave acima. Para aceitar qualquer valor, gere o código sem valor definido.",
        widget=forms.ClearableFileInput(attrs={"accept": "image/png,image/jpeg,image/webp"}),
    )
    remover_qr_pix = forms.BooleanField(label="Remover o QR Code cadastrado", required=False)
    campos_aparencia = ("paleta_cor_1", "paleta_cor_2", "tema_padrao_site")
    campos_pdf = ("pdf_papel", "pdf_orientacao", "pdf_fonte", "pdf_tamanho_fonte", "pdf_margem_vertical", "pdf_margem_horizontal")
    campos_logo = ("arquivo_logo_adaptavel", "logo_publico_adaptavel", "arquivo_logo_claro", "logo_publico_claro",
                   "arquivo_logo_escuro", "logo_publico_escuro")
    campos_redes = ("instagram_publico", "facebook_publico")
    campos_acao = ("acao_publica_rotulo", "acao_publica_url", "acao_publica_no_logo")
    campos_cabecalho = (*campos_logo, *campos_redes, *campos_acao)
    campos_apoio_pix = ("apoio_pix_ativo", "apoio_pix", "arquivo_apoio_pix_qr", "remover_qr_pix")
    outros_meios_apoio = (*((nome, campo) for nome, campo, _ in SERVICOS), ("Bitcoin", "apoio_bitcoin"), ("Ethereum", "apoio_ethereum"))
    campos_apoio = ("apoio_ativo", "apoio_texto", *campos_apoio_pix,
                    *(campo for _, valor in outros_meios_apoio for campo in (f"{valor}_ativo", valor)))

    class Meta:
        model = ConfiguracaoSite
        fields = [
            "nome_site", "descricao_seo", "rodape",
            "paleta_cor_1", "paleta_cor_2", "tema_padrao_site",
            "arquivo_logo_adaptavel", "logo_publico_adaptavel", "arquivo_logo_claro", "logo_publico_claro",
            "arquivo_logo_escuro", "logo_publico_escuro", "instagram_publico", "facebook_publico",
            "acao_publica_rotulo", "acao_publica_url", "acao_publica_no_logo", "modo_manutencao", "mensagem_manutencao",
            "pdf_papel", "pdf_orientacao", "pdf_fonte", "pdf_tamanho_fonte", "pdf_margem_vertical", "pdf_margem_horizontal",
            "apoio_ativo", "apoio_texto", "apoio_pix_ativo", "apoio_pix", "arquivo_apoio_pix_qr", "remover_qr_pix",
            "apoio_pagseguro_ativo", "apoio_pagseguro", "apoio_paypal_ativo", "apoio_paypal",
            "apoio_buymeacoffee_ativo", "apoio_buymeacoffee", "apoio_apoiase_ativo", "apoio_apoiase",
            "apoio_kofi_ativo", "apoio_kofi", "apoio_bitcoin_ativo", "apoio_bitcoin", "apoio_ethereum_ativo", "apoio_ethereum",
            "apoio_link_ativo", "apoio_link",
        ]
        labels = {
            "nome_site": "Nome do site", "descricao_seo": "Descrição para buscadores",
            "rodape": "Rodapé", "modo_manutencao": "Colocar o site público em manutenção",
            "mensagem_manutencao": "Mensagem de manutenção",
            "apoio_ativo": "Exibir página de apoio", "apoio_texto": "Texto da página de apoio",
            "apoio_pix": "Chave Pix pública", "apoio_pagseguro": "Link do PagBank (PagSeguro)",
            "apoio_bitcoin": "Endereço Bitcoin", "apoio_ethereum": "Endereço Ethereum",
            "apoio_link": "Link adicional de apoio",
        }
        widgets = {
            "paleta_cor_1": forms.TextInput(attrs={"type": "color"}),
            "paleta_cor_2": forms.TextInput(attrs={"type": "color"}),
            "rodape": EditorTexto("Rodapé", rows=3),
            "apoio_texto": EditorTexto("Texto da página de apoio", rows=4),
            "apoio_pix": forms.TextInput(attrs={"spellcheck": "false"}),
        }
        help_texts = {
            "acao_publica_rotulo": "Texto que os leitores verão no botão do menu, como Visitar a loja.",
            "acao_publica_url": "Endereço HTTPS que o botão abre. Para usar o mesmo destino ao clicar no logo, marque a opção abaixo.",
            "acao_publica_no_logo": "Use esta opção para substituir o link do logo, que por padrão abre a página inicial.",
            "apoio_pix": "Informe a chave cadastrada no banco, como uma chave aleatória ou um e-mail, para digitação ou cópia manual.",
            "instagram_publico": "Limpe o endereço para ocultar o ícone no site.",
            "facebook_publico": "Limpe o endereço para ocultar o ícone no site.",
        }

    def __init__(self, data=None, *args, **kwargs):
        if data is not None:
            data = data.copy()
            instance = kwargs.get("instance") or ConfiguracaoSite()
            for campo in (*self.campos_aparencia, *self.campos_pdf):
                if campo not in data:
                    data[campo] = getattr(instance, campo)
        super().__init__(data, *args, **kwargs)
        if not self.is_bound and not self.initial.get("nome_site"):
            self.initial["nome_site"] = settings.OWNPAPER_SITE_NAME

    @property
    def opcoes_apoio(self):
        return [(nome, self[f"{campo}_ativo"], self[campo]) for nome, campo in self.outros_meios_apoio]

    def clean_paleta_cor_1(self):
        return self.cleaned_data["paleta_cor_1"].lower()

    def clean_paleta_cor_2(self):
        return self.cleaned_data["paleta_cor_2"].lower()

    def clean_nome_site(self):
        return " ".join(self.cleaned_data["nome_site"].split())

    def clean_apoio_texto(self):
        return sanitizar_html(self.cleaned_data["apoio_texto"])

    def clean_apoio_pix(self):
        chave = self.cleaned_data["apoio_pix"]
        if chave.startswith("000201") and "BR.GOV.BCB.PIX" in chave.upper():
            raise ValidationError("Informe a chave Pix cadastrada no banco.")
        return chave

    def clean_rodape(self):
        return sanitizar_html(self.cleaned_data["rodape"])

    def clean(self):
        dados = super().clean()
        campos_acao = ("acao_publica_rotulo", "acao_publica_url")
        if all(campo in dados for campo in campos_acao) and bool(dados[campos_acao[0]]) != bool(dados[campos_acao[1]]):
            raise ValidationError("Informe o texto e a URL para exibir o botão no cabeçalho.")
        if dados.get("acao_publica_no_logo") and not dados.get("acao_publica_url"):
            self.add_error("acao_publica_url", "Informe o endereço que o logo deve abrir.")
        for campo in (*self.campos_redes, "acao_publica_url", *(campo for _, campo, _ in SERVICOS)):
            if dados.get(campo):
                try:
                    _endereco(dados[campo])
                except ValidationError as erro:
                    self.add_error(campo, erro)
        logo = dados.get("logo_publico_adaptavel")
        if logo and logo.pk != self.instance.logo_publico_adaptavel_id and not dados.get("arquivo_logo_adaptavel"):
            try:
                validar_mascara(midias._storage().path(logo.nome_arquivo))
            except ValidationError as erro:
                self.add_error("logo_publico_adaptavel", erro)
        return dados


class ConfiguracaoEnviosForm(forms.Form):
    campos_texto = ("orientacoes", "agradecimento", "canal_resposta", "prazo_resposta")

    orcid_obrigatorio = forms.BooleanField(
        label="Exigir ORCID em novas propostas", required=False,
        help_text="A autoria principal e as coautorias precisam ter ORCID na conta de leitor. Os identificadores aparecem na matéria publicada.",
    )
    modo_pares = forms.ChoiceField(
        label="Atribuição de revisores por pares", choices=ConfiguracaoSite.Pares.choices, required=False,
        help_text="O modo automático sorteia dois revisores a cada manuscrito recebido. O administrador também pode atribuir manualmente.",
    )
    revisao_cega = forms.BooleanField(
        label="Ocultar a autoria das novas propostas na revisão", required=False,
        help_text="O administrador recebe o original e libera uma cópia sem identificação. Os revisores têm acesso à cópia e aos pareceres.",
    )
    orientacoes = forms.CharField(
        label="Orientações para preparar o manuscrito", required=False, max_length=8000,
        widget=forms.Textarea(attrs={"rows": 8}),
        help_text="Este texto aparece antes do formulário público. Adapte-o à linha editorial do site ou deixe em branco para ocultá-lo.",
    )
    agradecimento = forms.CharField(
        label="Mensagem de agradecimento", required=False, max_length=1000, widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Aparece na confirmação após o envio bem-sucedido da proposta.",
    )
    canal_resposta = forms.CharField(
        label="Canal de resposta informado ao autor", required=False, max_length=250,
        help_text="Informe onde acompanhar o retorno. O OwnPaper envia as decisões registradas e seus anexos ao e-mail da conta de leitor.",
    )
    prazo_resposta = forms.CharField(
        label="Prazo estimado de resposta", required=False, max_length=250,
        help_text="Por exemplo, até 15 dias úteis a partir do recebimento.",
    )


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


def _salvar_configuracao(form, usuario):
    dados = {chave: form.cleaned_data[chave] for chave in form.Meta.fields
             if not chave.startswith("arquivo_") and chave != "remover_qr_pix"}
    if form.cleaned_data["remover_qr_pix"]:
        dados.update(apoio_pix_qr=None, apoio_pix_codigo="")
    uploads = [
        (f"arquivo_logo_{tema}", f"logo_publico_{tema}", titulo, tema)
        for tema, titulo in (("adaptavel", "Logo público · cor automática"), ("claro", "Logo público · tema claro"),
                             ("escuro", "Logo público · tema escuro"))
    ]
    uploads.append(("arquivo_apoio_pix_qr", "apoio_pix_qr", "QR Code Pix da página de apoio", None))
    arquivos = []
    salvo = False
    try:
        with transaction.atomic():
            for campo, campo_destino, titulo, modo_logo in uploads:
                arquivo = form.cleaned_data[campo]
                if not arquivo:
                    continue
                try:
                    imagem = midias.receber(usuario, arquivo, titulo, ArquivoMidia.Tipo.IMAGEM, modo_logo=modo_logo)
                except ValidationError as erro:
                    form.add_error(campo, erro)
                    transaction.set_rollback(True)
                    return False
                arquivos.append(imagem.nome_arquivo)
                midias._decidir(imagem.pk, usuario, "aprovar", "Imagem enviada nas configurações do site.")
                dados[campo_destino] = imagem
                if campo_destino == "apoio_pix_qr":
                    dados["apoio_pix_codigo"] = ""
            config, _ = ConfiguracaoSite.objects.update_or_create(pk=1, defaults=dados)
            registrar("site_configuracao_atualizada", usuario=usuario, alvo=config)
        salvo = True
        return salvo
    finally:
        if not salvo:
            for nome in arquivos:
                midias._storage().delete(nome)


@painel_required
@require_http_methods(["GET", "POST"])
def editar(request):
    _admin(request.user)
    atual = ConfiguracaoSite.objects.filter(pk=1).first() or ConfiguracaoSite(pk=1)
    form = ConfiguracaoForm(request.POST or None, files=request.FILES or None, instance=atual)
    if request.method == "POST" and form.is_valid() and _salvar_configuracao(form, request.user):
        messages.success(request, "Configuração salva.")
        return redirect("editorial:configuracao")
    return render(request, "editorial/configuracao.html", {
        "form": form, "cores_predefinidas": CORES_PREDEFINIDAS,
        "cor_primaria_padrao": COR_PRIMARIA_PADRAO, "cor_secundaria_padrao": COR_SECUNDARIA_PADRAO,
    })


@painel_required
@require_http_methods(["GET", "HEAD", "POST"])
def editar_submissoes(request):
    _admin(request.user)
    site = site_do_request(request)
    form = ConfiguracaoEnviosForm(
        request.POST if request.method == "POST" else None,
        initial={**site.textos_submissoes, "orcid_obrigatorio": site.submissoes_orcid_obrigatorio,
                 "modo_pares": site.submissoes_pares, "revisao_cega": site.submissoes_revisao_cega},
    )
    if request.method == "POST" and form.is_valid():
        obrigatorio = form.cleaned_data["orcid_obrigatorio"]
        modo_pares = form.cleaned_data["modo_pares"]
        with transaction.atomic():
            config, _ = ConfiguracaoSite.objects.update_or_create(pk=1, defaults={"submissoes_orcid_obrigatorio": obrigatorio})
            registrar("submissoes_orcid_configurado", usuario=request.user, alvo=config, request=request,
                      detalhes="obrigatório" if obrigatorio else "opcional")
            if modo_pares and config.submissoes_pares != modo_pares:
                config.submissoes_pares = modo_pares
                config.save(update_fields=["submissoes_pares"])
                registrar("submissoes_pares_configurados", usuario=request.user, alvo=config, request=request, detalhes=modo_pares)
            if config.submissoes_revisao_cega != form.cleaned_data["revisao_cega"]:
                config.submissoes_revisao_cega = form.cleaned_data["revisao_cega"]
                config.save(update_fields=["submissoes_revisao_cega"])
                registrar("submissoes_revisao_cega_configurada", usuario=request.user, alvo=config, request=request,
                          detalhes="ativada" if config.submissoes_revisao_cega else "desativada")
            pagina = config.paginas_funcionais.setdefault("submissoes", {})
            textos = {campo: form.cleaned_data[campo] for campo in form.campos_texto
                      if campo in form.data and form.cleaned_data[campo] != pagina.get(campo)}
            if textos:
                pagina.update(textos)
                config.save(update_fields=["paginas_funcionais"])
                registrar("submissoes_textos_configurados", usuario=request.user, alvo=config, request=request)
        messages.success(request, "Configuração de envios salva.")
        return redirect("editorial:config_submissoes")
    return render(request, "editorial/configuracao_submissoes.html", {"form": form})


@painel_required
@require_safe
def sugerir_cor(request):
    _admin(request.user)
    cor = request.GET.get("cor", "")
    opcoes = {"primaria": suggest_primary, "secundaria": suggest_secondary}
    sugerir = opcoes.get(request.GET.get("alvo", "secundaria"))
    if not sugerir:
        return JsonResponse({"erro": "Selecione a cor primária ou a cor secundária."}, status=400)
    try:
        validar_cor_hex(cor)
    except ValidationError:
        return JsonResponse({"erro": "Informe uma cor no formato #RRGGBB."}, status=400)
    return JsonResponse({"cor": sugerir(cor)})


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
