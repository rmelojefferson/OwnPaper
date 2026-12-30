import re
from pathlib import Path

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files import File
from django.db import transaction
from django.db.models import Q, Value
from django.db.models.functions import Lower, Replace
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape
from django.utils.safestring import mark_safe
from django.utils.text import normalize_newlines, slugify
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from .auditoria import registrar
from .arquivos import previa_imagem
from .autoria import ESTADOS_DA_FICHA, autor_da_submissao, autor_do_leitor, token_ficha_autoria
from .contas import painel_required
from . import revisao_submissoes as revisoes, turnstile
from .documentos_editaveis import ATRIBUTOS_SELETOR_EDITAVEL, MIMES, texto_para_previa
from .html import sanitizar_html
from .leitores import exigencia, leitor_atual
from .limites import consumir
from .midias import _responder_arquivo, _storage, receber
from .models import ArquivoMidia, ArquivoSubmissao, Autor, Coautoria, CoautoriaSubmissao, ConfiguracaoSite, Leitor, ParecerSubmissao, Publicacao, Submissao, VersaoPublicacao
from .orcid import normalizar_orcid, orcid_sem_formatacao
from .permissoes import GRUPO_REVISOR, pode_tratar_submissoes, tem_papel
from .rede import ip_da_requisicao
from .paginacao import pagina_de
from .siteconfig import site_do_request

Estado = Submissao.Estado
SESSAO_PROPOSTA_RECEBIDA = "ownpaper_proposta_recebida"
EXTENSOES_EDITAVEIS = {mime: extensao for extensao, mime in MIMES.items()}
MAX_IMAGENS = 6
MAX_MB_POR_IMAGEM = 10
MAX_MB_EM_IMAGENS = 15
LIMITE_POR_IMAGEM = MAX_MB_POR_IMAGEM * 1024 * 1024
LIMITE_EM_IMAGENS = MAX_MB_EM_IMAGENS * 1024 * 1024


class SeletorImagens(forms.ClearableFileInput):
    allow_multiple_selected = True


class ImagensDaProposta(forms.FileField):
    def clean(self, data, initial=None):
        limpar = super().clean
        arquivos = [limpar(arquivo, initial) for arquivo in (data or [])]
        if len(arquivos) > MAX_IMAGENS:
            raise ValidationError(f"Envie até {MAX_IMAGENS} imagens por proposta.")
        if any(arquivo.size > LIMITE_POR_IMAGEM for arquivo in arquivos):
            raise ValidationError(f"Cada imagem deve ter até {MAX_MB_POR_IMAGEM} MB.")
        if sum(arquivo.size for arquivo in arquivos) > LIMITE_EM_IMAGENS:
            raise ValidationError(f"O conjunto de imagens deve ter até {MAX_MB_EM_IMAGENS} MB.")
        return arquivos


class EnvioForm(forms.ModelForm):
    resumo = forms.CharField(label="Resumo", required=False, max_length=4000, widget=forms.Textarea(attrs={"rows": 4}))
    mensagem = forms.CharField(label="Mensagem", required=False, max_length=4000, widget=forms.Textarea(attrs={"rows": 4}))
    orcid = forms.CharField(label="ORCID", required=False, max_length=60)
    coautores = forms.CharField(
        label="Coautores da proposta", required=False, max_length=1550,
        help_text="Adicione até 10 contas. Cada pessoa confirma a coautoria em Meu perfil de leitor. Para digitar diretamente, separe os nomes de usuário por vírgula.",
    )
    exibir_orcid = forms.BooleanField(
        label="Exibir meu ORCID no perfil público e nas publicações", required=False,
        help_text="A equipe editorial pode consultar o identificador informado. Você pode mudar sua preferência no perfil de leitor.",
    )
    arquivo = forms.FileField(label="Arquivo Word ou Writer", widget=forms.ClearableFileInput(attrs=ATRIBUTOS_SELETOR_EDITAVEL),
                              help_text="Envie um DOCX ou ODT de até 10 MB. Envie as imagens em arquivos separados, no campo abaixo.")
    imagens = ImagensDaProposta(
        label="Imagens da proposta", required=False, widget=SeletorImagens(attrs={
            "accept": ".jpg,.jpeg,.png,.webp",
            "data-limite-arquivo": LIMITE_POR_IMAGEM,
            "data-limite-total": LIMITE_EM_IMAGENS,
            "data-limite-quantidade": MAX_IMAGENS,
        }),
        help_text=(f"Até {MAX_IMAGENS} arquivos JPG, PNG ou WebP. Use até {MAX_MB_POR_IMAGEM} MB e 35 megapixels por imagem, "
                   f"com {MAX_MB_EM_IMAGENS} MB no total. "
                   "Para a capa, prefira 16:9 (1600 × 900 px). No corpo da matéria, são aceitas imagens horizontais, verticais ou quadradas."),
    )
    consentimento = forms.BooleanField(label="Autorizo o uso destes dados para avaliação da proposta.")

    class Meta:
        model = Submissao
        fields = ["titulo", "resumo", "mensagem", "orcid", "exibir_orcid"]

    def __init__(self, *args, leitor, orcid_obrigatorio, **kwargs):
        super().__init__(*args, **kwargs)
        self.orcid_obrigatorio = orcid_obrigatorio
        self.fields["orcid"].required = orcid_obrigatorio
        self.fields["orcid"].disabled = orcid_obrigatorio
        self.fields["orcid"].error_messages["required"] = "Vincule seu ORCID em Meu perfil de leitor para enviar a proposta."
        self.fields["orcid"].help_text = (
            "O ORCID vem da sua conta de leitor e aparece na matéria. Coautores também precisam ter ORCID vinculado."
            if orcid_obrigatorio else "Campo opcional. Você pode informar o número ou o link do seu registro ORCID."
        )
        if orcid_obrigatorio:
            self.fields.pop("exibir_orcid")
        self.initial.update(orcid=leitor.orcid if orcid_obrigatorio else leitor.orcid_autoria, exibir_orcid=leitor.exibir_orcid)

    def clean_orcid(self):
        return normalizar_orcid(self.cleaned_data["orcid"])

    def clean_coautores(self):
        nomes = [nome.strip().removeprefix("@").lower() for nome in self.cleaned_data["coautores"].split(",") if nome.strip()]
        if len(nomes) > 10 or any(len(nome) > 150 for nome in nomes):
            raise ValidationError("Informe até 10 nomes de usuário de até 150 caracteres.")
        for nome in nomes:
            UnicodeUsernameValidator()(nome)
        if len(set(nomes)) != len(nomes):
            raise ValidationError("Informe cada coautor uma vez.")
        return nomes

    def clean(self):
        dados = super().clean()
        if dados.get("exibir_orcid") and "orcid" in dados and not dados["orcid"]:
            self.add_error("orcid", "Informe o ORCID que deseja exibir.")
        return dados


class LiberacaoFichaForm(forms.Form):
    coautor = forms.IntegerField(min_value=1, max_value=2147483647, required=False, widget=forms.HiddenInput)
    ficha_liberada = forms.BooleanField(
        label="Liberar a ficha pública para este autor", required=False,
        help_text="O autor poderá completar a ficha pela conta de leitor. Ela aparecerá no site após ser salva e haver uma matéria no ar.",
    )


class VersaoCegaForm(forms.Form):
    original = forms.UUIDField(widget=forms.HiddenInput)
    arquivo = forms.FileField(
        label="Manuscrito sem identificação", widget=forms.ClearableFileInput(attrs=ATRIBUTOS_SELETOR_EDITAVEL),
        help_text="Envie um DOCX ou ODT sem nomes, afiliações, agradecimentos ou outras informações que identifiquem a autoria.",
    )
    revisado = forms.BooleanField(label="Conferi o texto, as tabelas e os links da cópia antes de liberá-la")


class ComplementoForm(forms.ModelForm):
    texto_final = forms.CharField(label="Texto final", max_length=120000, widget=forms.Textarea(attrs={"rows": 12}))
    arquivo_final = forms.FileField(label="Versão revisada ou final", required=False,
                                  widget=forms.ClearableFileInput(attrs=ATRIBUTOS_SELETOR_EDITAVEL),
                                  help_text="Envie um DOCX ou ODT de até 10 MB. As versões anteriores ficam no histórico da proposta.")

    class Meta:
        model = Submissao
        fields = ["nome_publico", "mini_bio", "arquivo_final", "texto_final"]
        labels = {"nome_publico": "Nome de exibição"}

    campos_ficha = ("nome_publico", "mini_bio", "texto_final")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Fichas antigas com biografias longas continuam editáveis.
        self.fields["mini_bio"] = forms.CharField(
            label="Mini bio", required=False, max_length=max(4000, len(self.instance.mini_bio)),
            widget=forms.Textarea(attrs={"rows": 4}),
        )
        if self.instance.arquivo.content_type in MIMES.values():
            self.fields.pop("texto_final")


class DecisaoImagemForm(forms.Form):
    arquivo = forms.UUIDField()
    uso = forms.ChoiceField(choices=[("usar", "Usar na matéria"), ("recusar", "Excluir da seleção da matéria")])


def _receber_editavel(usuario, arquivo, titulo, *, preservar_revisao=False):
    return receber(usuario, arquivo, titulo, "documento", confidencial=True, editavel=True, preservar_revisao=preservar_revisao)


def _limpar_midia_rejeitada(midia):
    if midia is not None:
        midia.delete()
        _storage().delete(midia.nome_arquivo)


@require_safe
def modelo(request, extensao):
    if extensao not in MIMES:
        raise Http404
    nome = f"modelo-manuscrito.{extensao}"
    arquivo = Path(__file__).with_name("manuscritos") / nome
    return FileResponse(arquivo.open("rb"), filename=nome, as_attachment=True, content_type=MIMES[extensao])


def _contas_do_envio(form, leitor, *, bloquear=False):
    nomes = form.cleaned_data["coautores"]
    contas = Leitor.objects.alias(username_ci=Lower("nome_usuario")).filter(
        Q(pk=leitor.pk) | Q(username_ci__in=nomes), ativo=True,
    ).exclude(usuario__is_active=False).order_by("pk")
    if bloquear:
        contas = contas.select_for_update(of=("self",))
    contas = {conta.pk: conta for conta in contas}
    if leitor.pk not in contas:
        raise ValidationError("Entre novamente na sua conta de leitor para enviar a proposta.")
    leitor = contas.pop(leitor.pk)
    coautores = {conta.nome_usuario.lower(): conta for conta in contas.values()}
    if leitor.nome_usuario and leitor.nome_usuario.lower() in nomes:
        raise ValidationError("Sua conta já está vinculada como autora principal.")
    if any(nome not in coautores for nome in nomes):
        raise ValidationError("Confira se todos os nomes de usuário pertencem a contas de leitor ativas.")
    coautores = [coautores[nome] for nome in nomes]
    if form.orcid_obrigatorio:
        if leitor.orcid != form.cleaned_data["orcid"]:
            raise ValidationError("O ORCID da conta de leitor mudou. Abra o formulário novamente.")
        try:
            identificadores = [normalizar_orcid(conta.orcid) for conta in coautores]
        except ValidationError:
            identificadores = []
        if len(identificadores) != len(coautores) or not all(identificadores):
            raise ValidationError("Todos os coautores precisam vincular o ORCID em Meu perfil de leitor.")
        if len(set([leitor.orcid, *identificadores])) != len(identificadores) + 1:
            raise ValidationError("Cada pessoa da autoria precisa ter um ORCID próprio.")
    return leitor, coautores


@transaction.atomic
def _registrar_envio(form, leitor, midia, imagens, *, sorteio_automatico, revisao_cega):
    leitor, coautores = _contas_do_envio(form, leitor, bloquear=True)
    submissao = form.save(commit=False)
    submissao.arquivo = midia
    submissao.leitor = leitor
    submissao.orcid_publicacao_obrigatorio = form.orcid_obrigatorio
    submissao.orcid_coautores_obrigatorio = form.orcid_obrigatorio
    submissao.revisao_pares_automatica = sorteio_automatico
    submissao.revisao_cega = revisao_cega
    submissao.vinculo_autoria_obrigatorio = True
    submissao.save()
    CoautoriaSubmissao.objects.bulk_create([
        CoautoriaSubmissao(submissao=submissao, leitor=conta, ordem=ordem,
                          orcid=conta.orcid if form.orcid_obrigatorio else "")
        for ordem, conta in enumerate(coautores, start=1)
    ])
    for imagem in imagens:
        ArquivoSubmissao.objects.create(submissao=submissao, arquivo=imagem, tipo=ArquivoSubmissao.Tipo.IMAGEM)
    if submissao.orcid and "exibir_orcid" in form.cleaned_data:
        leitor.exibir_orcid = form.cleaned_data["exibir_orcid"]
        leitor.save(update_fields=["exibir_orcid"])
    registrar("submissao_recebida", alvo=submissao)
    revisoes.atribuir_no_recebimento(submissao)


@never_cache
@require_http_methods(["GET", "POST"])
def enviar(request):
    if not settings.OWNPAPER_SUBMISSOES_ATIVAS:
        raise Http404
    leitor = leitor_atual(request)
    if leitor is None:
        return exigencia(request)
    site = site_do_request(request)
    if request.method == "GET" and request.session.pop(SESSAO_PROPOSTA_RECEBIDA, None) == leitor.pk:
        return render(request, "editorial/submissao_enviar.html", {"confirmacao": site.textos_submissoes})
    form = EnvioForm(
        request.POST if request.method == "POST" else None, request.FILES if request.method == "POST" else None, leitor=leitor,
        orcid_obrigatorio=site.submissoes_orcid_obrigatorio,
    )
    if request.method == "POST" and form.is_valid() and turnstile.verificar(form, request, "submissao"):
        if not consumir("submissao", ip_da_requisicao(request), leitor.email, limite_ip=3, limite_email=2):
            form.add_error(None, "Aguarde antes de enviar outra proposta.")
        else:
            midia, imagens = None, []
            campo = "coautores"
            try:
                _contas_do_envio(form, leitor)
                campo = "arquivo"
                midia = _receber_editavel(None, form.cleaned_data["arquivo"], form.cleaned_data["titulo"])
                campo = "imagens"
                for arquivo in form.cleaned_data["imagens"]:
                    imagens.append(receber(None, arquivo, Path(arquivo.name).stem[:255], "imagem", confidencial=True))
                campo = "coautores"
                _registrar_envio(form, leitor, midia, imagens,
                                 sorteio_automatico=site.submissoes_pares == ConfiguracaoSite.Pares.AUTOMATICO,
                                 revisao_cega=site.submissoes_revisao_cega)
            except ValidationError as erro:
                form.add_error(campo, erro)
                for item in (midia, *imagens):
                    _limpar_midia_rejeitada(item)
            except BaseException:
                for item in (midia, *imagens):
                    _limpar_midia_rejeitada(item)
                raise
            else:
                request.session[SESSAO_PROPOSTA_RECEBIDA] = leitor.pk
                return redirect("editorial:submissao_enviar")
    return render(request, "editorial/submissao_enviar.html", {
        "form": form, "orientacoes": site.textos_submissoes["orientacoes"],
        "orcid_faltando": form.orcid_obrigatorio and not leitor.orcid,
        "revisao_cega": site.submissoes_revisao_cega,
    })


@never_cache
@require_safe
def buscar_coautores(request):
    if not settings.OWNPAPER_SUBMISSOES_ATIVAS:
        raise Http404
    leitor = leitor_atual(request)
    if leitor is None:
        return JsonResponse({"erro": "Entre com sua conta de leitor para buscar coautores."}, status=403)
    termo = request.GET.get("q", "").strip()
    if not 3 <= len(termo) <= 100 or "\x00" in termo:
        return JsonResponse({"erro": "Digite ao menos três caracteres do nome de usuário ou seis dígitos do ORCID."}, status=400)
    if not consumir("busca_coautores", ip_da_requisicao(request), leitor.email, limite_ip=80, limite_email=30):
        return JsonResponse({"erro": "Aguarde alguns minutos para buscar novamente."}, status=429)
    contas = Leitor.objects.filter(ativo=True).exclude(pk=leitor.pk).exclude(nome_usuario="").exclude(usuario__is_active=False)
    orcid_obrigatorio = site_do_request(request).submissoes_orcid_obrigatorio
    if orcid_obrigatorio:
        contas = contas.exclude(orcid="")
    orcid_visivel = Q(exibir_orcid=True) | Q(orcid_busca_coautoria=True)
    try:
        orcid = normalizar_orcid(termo)
    except ValidationError:
        username = termo.removeprefix("@")
        if len(username) < 3:
            return JsonResponse({"contas": []})
        correspondencia = Q(nome_usuario__icontains=username)
        parte_orcid = orcid_sem_formatacao(termo)
        if len(parte_orcid) < 16 and re.fullmatch(r"[0-9]{6,15}X?", parte_orcid):
            contas = contas.alias(orcid_busca=Replace("orcid", Value("-"), Value("")))
            trecho_orcid = Q(orcid_busca__contains=parte_orcid)
            if not orcid_obrigatorio:
                contas = contas.alias(orcid_autor_busca=Replace("autor__orcid", Value("-"), Value("")))
                trecho_orcid |= Q(orcid="", orcid_autor_busca__contains=parte_orcid)
            correspondencia |= orcid_visivel & trecho_orcid
        contas = contas.filter(correspondencia)
    else:
        correspondencia = Q(orcid=orcid)
        if not orcid_obrigatorio:
            correspondencia |= Q(orcid="", autor__orcid=orcid)
        contas = contas.filter(orcid_visivel, correspondencia)
    return JsonResponse({"contas": list(contas.order_by("nome_usuario").values_list("nome_usuario", flat=True)[:8])})


@never_cache
@require_http_methods(["GET", "POST"])
def complementar(request, token):
    leitor = leitor_atual(request)
    if leitor is None:
        return exigencia(request)
    submissao = get_object_or_404(Submissao.objects.select_related("arquivo"), token=token, leitor=leitor)
    pode_complementar = submissao.estado in (Estado.ACEITA, Estado.AJUSTES)
    if request.method == "POST" and not pode_complementar:
        raise PermissionDenied
    form = ComplementoForm(request.POST or None, request.FILES or None, instance=submissao)
    if request.method == "POST" and form.is_valid() and turnstile.verificar(form, request, "submissao_complemento"):
        if not consumir("submissao_complemento", ip_da_requisicao(request), leitor.email, limite_ip=8, limite_email=5):
            form.add_error(None, "Aguarde antes de atualizar a proposta novamente.")
        else:
            midia = None
            try:
                if arquivo := form.cleaned_data["arquivo_final"]:
                    midia = _receber_editavel(None, arquivo, submissao.titulo)
            except ValidationError as erro:
                form.add_error("arquivo_final", erro)
            else:
                try:
                    _salvar_complemento(submissao.pk, leitor, form, midia)
                except BaseException:
                    _limpar_midia_rejeitada(midia)
                    raise
                messages.success(request, "Informações da proposta atualizadas.")
                return redirect("editorial:home")
    return render(request, "editorial/submissao_complementar.html", {
        "submissao": submissao, "form": form if pode_complementar else None, "arquivos": submissao.arquivos_adicionais.all(),
        "token_ficha_autoria": token_ficha_autoria(leitor),
    })


@transaction.atomic
def _salvar_complemento(pk, leitor, form, midia):
    atual = get_object_or_404(Submissao.objects.select_for_update(), pk=pk, leitor=leitor,
                              estado__in=[Estado.ACEITA, Estado.AJUSTES])
    campos = [campo for campo in form.campos_ficha if campo in form.cleaned_data]
    for campo in campos:
        setattr(atual, campo, form.cleaned_data[campo])
    if midia is not None and atual.estado == Estado.AJUSTES:
        atual.estado = Estado.TRIAGEM
        campos.append("estado")
    atual.save(update_fields=[*campos, "atualizada_em"])
    if midia is not None:
        ArquivoSubmissao.objects.create(submissao=atual, arquivo=midia, tipo=ArquivoSubmissao.Tipo.AUTOR)
        revisoes.atribuir_no_recebimento(atual)
    registrar("submissao_ficha_atualizada", alvo=atual)


def _equipe(user):
    if not pode_tratar_submissoes(user):
        raise PermissionDenied


@painel_required
@require_safe
def lista(request):
    _equipe(request.user)
    pendencias = Submissao.objects.select_related("leitor").only("titulo", "leitor__nome", "estado", "criada_em", "revisao_cega")
    estado = request.GET.get("estado")
    if estado in Estado.values:
        pendencias = pendencias.filter(estado=estado)
    return render(request, "editorial/submissoes.html", {
        "pagina": pagina_de(request, pendencias), "estados": Estado.choices, "estado": estado,
    })


def _registrar_decisao(request, submissao, form, acao):
    midia = None
    try:
        if arquivo := form.cleaned_data["arquivo_revisao"]:
            midia = _receber_editavel(request.user, arquivo, submissao.titulo, preservar_revisao=True)
    except ValidationError as erro:
        form.add_error("arquivo_revisao", erro)
        return False
    dados = form.cleaned_data
    argumentos = (submissao.pk, request.user, dados["estado"], dados["observacao"], midia)
    try:
        if acao == "parecer":
            respondeu = revisoes.registrar_parecer(*argumentos, rodada_id=dados["rodada"])
        elif acao == "concluir_pares":
            revisoes.concluir_divergencia(*argumentos, rodada_id=dados["rodada"])
            respondeu = True
        else:
            revisoes.decidir(*argumentos, versao=dados["versao"])
            respondeu = True
    except ValidationError as erro:
        _limpar_midia_rejeitada(midia)
        form.add_error(None, erro)
        return False
    except BaseException:
        _limpar_midia_rejeitada(midia)
        raise
    messages.success(request, "Decisão registrada." if respondeu else "Parecer registrado para a avaliação editorial.")
    return True


@transaction.atomic
def _salvar_imagem(pk, usuario, dados):
    if not tem_papel(usuario, GRUPO_REVISOR):
        raise PermissionDenied
    proposta = get_object_or_404(Submissao.objects.select_for_update(), pk=pk)
    if not _pode_selecionar_imagens(proposta, usuario):
        raise PermissionDenied
    item = get_object_or_404(proposta.arquivos_adicionais, arquivo_id=dados["arquivo"], tipo=ArquivoSubmissao.Tipo.IMAGEM)
    item.usar_na_materia = dados["uso"] == "usar"
    item.save(update_fields=["usar_na_materia"])
    registrar("submissao_imagem_selecionada", usuario=usuario, alvo=proposta, detalhes="usar" if item.usar_na_materia else "recusar")


def _pode_selecionar_imagens(proposta, usuario):
    return (
        proposta.estado not in (Estado.REJEITADA, Estado.CONVERTIDA) and tem_papel(usuario, GRUPO_REVISOR)
        and (not proposta.revisao_cega or usuario.is_superuser)
    )


def _paragrafos(texto):
    return "".join(f"<p>{escape(bloco)}</p>" for bloco in normalize_newlines(texto).split("\n\n") if bloco.strip())


def _converter(pk, user):
    anexos = []
    try:
        with transaction.atomic():
            submissao = get_object_or_404(Submissao.objects.select_for_update(), pk=pk)
            if submissao.estado != Estado.ACEITA:
                raise ValidationError("A proposta precisa estar aceita.")
            if submissao.vinculo_autoria_obrigatorio and not (submissao.leitor_id and submissao.leitor.ativo):
                raise ValidationError("A proposta precisa estar vinculada a uma conta de leitor ativa.")
            convites = submissao.coautorias.exclude(estado=Coautoria.Estado.REJEITADA).select_related("leitor")
            if any(
                item.estado != Coautoria.Estado.CONFIRMADA or not item.decidida_em or not item.leitor_id or not item.leitor.ativo
                for item in convites
            ):
                raise ValidationError("Aguarde a confirmação dos coautores em suas contas de leitor.")
            imagens = submissao.arquivos_adicionais.filter(tipo=ArquivoSubmissao.Tipo.IMAGEM, usar_na_materia=True).select_related("arquivo")
            for item in imagens:
                with _storage().open(item.arquivo.nome_arquivo, "rb") as arquivo:
                    copia = receber(None, File(arquivo, name=item.arquivo.nome_arquivo), item.arquivo.titulo, "imagem")
                    anexos.append(copia)
            return _criar_rascunho(submissao, user, anexos, convites)
    except BaseException:
        for midia in anexos:
            _storage().delete(midia.nome_arquivo)
        raise


def _criar_rascunho(submissao, user, anexos, convites):
    leitores = {item.leitor_id: item.leitor for item in convites}
    if submissao.leitor_id:
        leitores[submissao.leitor_id] = submissao.leitor
    autores = {
        pk: autor_da_submissao(submissao) if pk == submissao.leitor_id else autor_do_leitor(leitores[pk])
        for pk in sorted(leitores)
    }
    autor = autores.get(submissao.leitor_id)
    base = slugify(submissao.titulo, allow_unicode=True)[:200] or "proposta"
    publicacao = Publicacao.objects.create(responsavel=user, slug=f"{base}-{submissao.token.hex[:12]}")
    versao = VersaoPublicacao.objects.create(
        publicacao=publicacao, criada_por=user, autor=autor, titulo=submissao.titulo,
        corpo=sanitizar_html(_paragrafos(submissao.texto_final)),
        resumo=sanitizar_html(_paragrafos(submissao.resumo)),
    )
    if anexos:
        versao.anexos.set(anexos)
    if autor:
        Coautoria.objects.create(
            versao=versao, autor=autor, estado=Coautoria.Estado.CONFIRMADA, decidida_em=timezone.now(),
        )
    Coautoria.objects.bulk_create([
        Coautoria(versao=versao, autor=autores[item.leitor_id], ordem=item.ordem,
                  estado=Coautoria.Estado.CONFIRMADA, decidida_em=item.decidida_em,
                  decidida_por_id=item.leitor.usuario_id, aceite_explicito=True)
        for item in convites
    ])
    publicacao.versao_atual = versao
    publicacao.save(update_fields=["versao_atual"])
    submissao.publicacao = publicacao
    submissao.estado = Estado.CONVERTIDA
    submissao.save(update_fields=["estado", "publicacao", "atualizada_em"])
    registrar("submissao_convertida", usuario=user, alvo=submissao)
    return publicacao


@transaction.atomic
def _salvar_liberacao_ficha(pk, usuario, liberar, coautor_id):
    if not usuario.is_superuser:
        raise PermissionDenied
    proposta = get_object_or_404(Submissao.objects.select_for_update(), pk=pk, estado__in=ESTADOS_DA_FICHA, leitor__isnull=False)
    leitor = proposta.leitor
    if coautor_id:
        leitor = get_object_or_404(
            proposta.coautorias.select_related("leitor"), pk=coautor_id, leitor__isnull=False, estado=Coautoria.Estado.CONFIRMADA,
        ).leitor
    if not leitor.ativo:
        raise PermissionDenied
    if liberar:
        autor = autor_do_leitor(leitor) if coautor_id else autor_da_submissao(proposta)
    else:
        autor = Autor.objects.select_for_update().filter(leitor=leitor).first()
    if autor and autor.ficha_liberada != liberar:
        autor.ficha_liberada = liberar
        autor.save(update_fields=["ficha_liberada"])
        registrar("ficha_autoria_liberada" if liberar else "ficha_autoria_revogada", usuario=usuario, alvo=autor)


def _liberar_versao_cega(request, submissao, form):
    midia = None
    try:
        midia = _receber_editavel(request.user, form.cleaned_data["arquivo"], "Manuscrito para revisão cega")
        with transaction.atomic():
            proposta = Submissao.objects.select_for_update().get(pk=submissao.pk)
            original = revisoes.manuscrito_atual(proposta)
            if (
                proposta.estado not in revisoes.ESTADOS_COM_PARES or original != form.cleaned_data["original"]
                or revisoes.manuscrito_cego(proposta, original)
            ):
                raise ValidationError("O manuscrito mudou ou a cópia já foi liberada. Reabra a proposta.")
            proposta.versoes_cegas.create(original_id=original, arquivo=midia)
            registrar("submissao_versao_cega_liberada", usuario=request.user, alvo=proposta)
    except ValidationError as erro:
        _limpar_midia_rejeitada(midia)
        form.add_error(None, erro)
        return False
    except BaseException:
        _limpar_midia_rejeitada(midia)
        raise
    return True


@painel_required
@never_cache
@require_http_methods(["GET", "POST"])
def detalhe(request, pk):
    _equipe(request.user)
    submissao = get_object_or_404(Submissao.objects.select_related("leitor", "leitor__autor", "arquivo"), pk=pk)
    acao = request.POST.get("acao") if request.method == "POST" else ""
    rodada = submissao.rodadas_revisao.first()
    pareceres = list(rodada.pareceres.select_related("revisor", "arquivo")) if rodada else []
    meu_parecer = next((parecer for parecer in pareceres if parecer.revisor_id == request.user.pk), None)
    ativa = bool(rodada and rodada.encerrada_em is None)
    manuscrito = rodada.manuscrito_id if ativa else revisoes.manuscrito_atual(submissao)
    ocultar_autoria = submissao.revisao_cega and not request.user.is_superuser
    versao_cega = revisoes.manuscrito_cego(submissao, manuscrito) if submissao.revisao_cega else None
    form_cego = None
    if submissao.revisao_cega and request.user.is_superuser and not versao_cega and submissao.estado in revisoes.ESTADOS_COM_PARES:
        form_cego = VersaoCegaForm(
            request.POST if acao == "versao_cega" else None, request.FILES if acao == "versao_cega" else None,
            initial={"original": manuscrito}, auto_id="versao-cega-%s",
        )
    opcoes = {}
    impedido = revisoes.participa_da_proposta(submissao, request.user)
    if rodada is None and not submissao.revisao_pares_automatica and tem_papel(request.user, GRUPO_REVISOR) and not impedido:
        opcoes["decidir"] = revisoes.TRANSICOES.get(submissao.estado, ())
    if ativa and meu_parecer and tem_papel(request.user, GRUPO_REVISOR) and not impedido:
        opcoes["parecer"] = revisoes.PARECERES
    if ativa and request.user.is_superuser and not impedido and revisoes.pareceres_divergentes(pareceres):
        opcoes["concluir_pares"] = (Estado.AJUSTES, Estado.REJEITADA)
    pode_ler_copia = versao_cega and (not rodada or meu_parecer or request.user.is_superuser)
    if ocultar_autoria and not pode_ler_copia:
        opcoes.clear()
    inicial = {"versao": submissao.atualizada_em.isoformat(), "rodada": rodada.pk if rodada else None}
    formularios = {
        nome: revisoes.DecisaoForm(
            request.POST if acao == nome else None, request.FILES if acao == nome else None, estados=estados,
            initial=({**inicial, "estado": meu_parecer.estado, "observacao": meu_parecer.observacao} if nome == "parecer" else inicial),
            auto_id=f"{nome}-%s",
        ) for nome, estados in opcoes.items() if estados
    }
    atribuicao = None
    aguardando_pares = submissao.revisao_pares_automatica and revisoes.pode_abrir_rodada(submissao, rodada)
    pode_sortear = False
    if request.user.is_superuser and revisoes.pode_abrir_rodada(submissao, rodada):
        atribuicao = revisoes.AtribuirParesForm(request.POST if acao == "atribuir_pares" else None, proposta=submissao)
        pode_sortear = aguardando_pares or site_do_request(request).submissoes_pares != ConfiguracaoSite.Pares.MANUAL
    pode_converter = submissao.estado == Estado.ACEITA and not ocultar_autoria
    form_ficha = None
    convites = submissao.coautorias.select_related("leitor", "leitor__autor")
    fichas = []
    if not ocultar_autoria and request.user.is_superuser:
        fichas = [pessoa for pessoa in [submissao.leitor, *(item.leitor for item in convites)] if pessoa]
    fichas_coautores = []
    if request.user.is_superuser and submissao.leitor_id and submissao.leitor.ativo and submissao.estado in ESTADOS_DA_FICHA:
        liberada = Autor.objects.filter(leitor_id=submissao.leitor_id).values_list("ficha_liberada", flat=True).first()
        form_ficha = LiberacaoFichaForm(
            request.POST if acao == "ficha_autoria" else None, initial={"ficha_liberada": liberada},
        )
        fichas_coautores = [
            (item.leitor, LiberacaoFichaForm(initial={
                "coautor": item.pk, "ficha_liberada": getattr(getattr(item.leitor, "autor", None), "ficha_liberada", False),
            }, auto_id=f"coautor-{item.pk}-%s"))
            for item in convites if item.estado == Coautoria.Estado.CONFIRMADA and item.leitor_id and item.leitor.ativo
        ]
    erro_rascunho = ""
    if request.method == "POST":
        if acao == "versao_cega":
            if form_cego is None:
                raise PermissionDenied
            if form_cego.is_valid() and _liberar_versao_cega(request, submissao, form_cego):
                messages.success(request, "Cópia liberada para revisão cega.")
                return redirect("editorial:submissao_detalhe", pk=pk)
        elif acao in ("decidir", "parecer", "concluir_pares"):
            form = formularios.get(acao)
            if form is None:
                raise PermissionDenied
            if form.is_valid() and _registrar_decisao(request, submissao, form, acao):
                return redirect("editorial:submissao_detalhe", pk=pk)
        elif acao in ("atribuir_pares", "sortear_pares"):
            sorteio = acao == "sortear_pares"
            if atribuicao is None or (sorteio and not pode_sortear):
                raise PermissionDenied
            if sorteio or atribuicao.is_valid():
                nomes = None if sorteio else (atribuicao.cleaned_data["primeiro"], atribuicao.cleaned_data["segundo"])
                try:
                    revisoes.atribuir_pares(pk, request.user, nomes)
                except ValidationError as erro:
                    if sorteio:
                        messages.error(request, " ".join(erro.messages))
                        return redirect("editorial:submissao_detalhe", pk=pk)
                    atribuicao.add_error(None, erro)
                else:
                    messages.success(request, "Revisão por pares iniciada.")
                    return redirect("editorial:submissao_detalhe", pk=pk)
        elif acao == "imagem":
            imagem = DecisaoImagemForm(request.POST)
            if not imagem.is_valid():
                raise Http404
            _salvar_imagem(pk, request.user, imagem.cleaned_data)
            messages.success(request, "Seleção da imagem para a matéria atualizada.")
            return redirect(reverse("editorial:submissao_detalhe", args=[pk]) + "#imagens")
        elif acao == "ficha_autoria":
            if form_ficha is None:
                raise PermissionDenied
            if form_ficha.is_valid():
                _salvar_liberacao_ficha(pk, request.user, form_ficha.cleaned_data["ficha_liberada"], form_ficha.cleaned_data["coautor"])
                messages.success(request, "Acesso à ficha de autor atualizado.")
                return redirect("editorial:submissao_detalhe", pk=pk)
        elif acao == "converter":
            if not pode_converter:
                raise PermissionDenied
            try:
                publicacao = _converter(pk, request.user)
            except ValidationError as erro:
                erro_rascunho = " ".join(erro.messages)
            else:
                messages.success(request, "Rascunho criado. Use o manuscrito e os arquivos da proposta para montar a matéria.")
                return redirect("editorial:editar_publicacao", pk=publicacao.pk)
    return render(request, "editorial/submissao_detalhe.html", {
        "submissao": submissao, "pode_converter": pode_converter, "formularios": formularios,
        "atribuicao": atribuicao, "rodada": rodada, "aguardando_pares": aguardando_pares, "pode_sortear": pode_sortear,
        "pareceres": pareceres if meu_parecer or request.user.is_superuser else (),
        "arquivos": submissao.arquivos_adicionais.exclude(tipo=ArquivoSubmissao.Tipo.IMAGEM).select_related("arquivo", "envio"),
        "imagens": submissao.arquivos_adicionais.filter(tipo=ArquivoSubmissao.Tipo.IMAGEM).select_related("arquivo"),
        "pode_selecionar_imagens": _pode_selecionar_imagens(submissao, request.user),
        "erro_rascunho": erro_rascunho, "form_ficha": form_ficha,
        "convites": convites, "fichas_coautores": fichas_coautores,
        "manuscrito_atual": manuscrito, "ocultar_autoria": ocultar_autoria,
        "fichas": fichas, "form_cego": form_cego, "versao_cega": versao_cega if pode_ler_copia else None,
    })


def _midia_no_painel(request, submissao, arquivo):
    if submissao.revisao_cega and not request.user.is_superuser:
        if arquivo is not None:
            raise Http404
        rodada = submissao.rodadas_revisao.first()
        if rodada and not rodada.pareceres.filter(revisor=request.user).exists():
            raise PermissionDenied
        original = rodada.manuscrito_id if rodada and not rodada.encerrada_em else revisoes.manuscrito_atual(submissao)
        versao = revisoes.manuscrito_cego(submissao, original)
        if not versao:
            raise Http404
        return versao.arquivo
    if arquivo and request.user.is_superuser:
        versao = submissao.versoes_cegas.filter(arquivo_id=arquivo).select_related("arquivo").first()
        if versao:
            return versao.arquivo
    return _midia_da_submissao(submissao, arquivo)


@painel_required
@never_cache
@require_safe
def pdf(request, pk, arquivo=None):
    _equipe(request.user)
    submissao = get_object_or_404(Submissao.objects.select_related("arquivo"), pk=pk)
    midia = _midia_no_painel(request, submissao, arquivo)
    nome = f"manuscrito.{EXTENSOES_EDITAVEIS[midia.content_type]}" if submissao.revisao_cega and not request.user.is_superuser else None
    return _responder_arquivo(request, midia, baixar=True, nome=nome)


@painel_required
@never_cache
@require_safe
def previa(request, pk, arquivo=None):
    _equipe(request.user)
    submissao = get_object_or_404(Submissao.objects.select_related("arquivo"), pk=pk)
    midia = _midia_no_painel(request, submissao, arquivo)
    extensao = EXTENSOES_EDITAVEIS.get(midia.content_type)
    contexto = {"submissao": submissao, "midia": midia, "ocultar_autoria": submissao.revisao_cega and not request.user.is_superuser}
    variante = request.GET.get("imagem")
    if midia.tipo == ArquivoMidia.Tipo.IMAGEM and variante == "compacta":
        try:
            dados = previa_imagem(_storage().path(midia.nome_arquivo))
        except (OSError, ValueError):
            raise Http404 from None
        return HttpResponse(dados, content_type="image/webp")
    if midia.content_type == "application/pdf" or (midia.tipo == ArquivoMidia.Tipo.IMAGEM and variante == "1"):
        return _responder_arquivo(request, midia)
    if arquivo is None:
        contexto["baixar"] = reverse("editorial:submissao_pdf", args=[pk])
    else:
        contexto["baixar"] = reverse("editorial:submissao_arquivo_painel", args=[pk, arquivo])
    if midia.tipo == ArquivoMidia.Tipo.IMAGEM:
        contexto["imagem"] = request.path + "?imagem=compacta"
        contexto["imagem_original"] = request.path + "?imagem=1"
        contexto["pode_selecionar_imagens"] = _pode_selecionar_imagens(submissao, request.user)
    elif extensao:
        try:
            texto = texto_para_previa(_storage().path(midia.nome_arquivo), extensao)
            contexto["conteudo"] = mark_safe(sanitizar_html(texto))
        except ValidationError:
            contexto["erro"] = "A prévia do documento não pôde ser gerada. Use o botão Baixar arquivo para abri-lo."
    return render(request, "editorial/submissao_previa.html", contexto)


@painel_required
@never_cache
@require_safe
def arquivo_parecer(request, pk, parecer):
    _equipe(request.user)
    item = get_object_or_404(ParecerSubmissao.objects.select_related("arquivo"), pk=parecer, rodada__submissao_id=pk, arquivo__isnull=False)
    if not (request.user.is_superuser or (
        tem_papel(request.user, GRUPO_REVISOR) and item.rodada.pareceres.filter(revisor=request.user).exists()
    )):
        raise PermissionDenied
    return _responder_arquivo(request, item.arquivo, baixar=True)


@never_cache
@require_safe
def arquivo_autor(request, token, arquivo=None):
    leitor = leitor_atual(request)
    if leitor is None:
        return exigencia(request)
    submissao = get_object_or_404(Submissao.objects.select_related("arquivo"), token=token, leitor=leitor)
    midia = _midia_da_submissao(submissao, arquivo)
    return _responder_arquivo(request, midia, baixar=midia.content_type != "application/pdf")


def _midia_da_submissao(submissao, arquivo):
    if arquivo is None:
        return submissao.arquivo
    return get_object_or_404(submissao.arquivos_adicionais.select_related("arquivo"), arquivo_id=arquivo).arquivo
