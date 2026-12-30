import hashlib
import re
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files import File
from django.core.files.storage import FileSystemStorage
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.views.decorators.http import require_http_methods, require_safe

from .antivirus import verificar_fluxo
from .arquivos import SANITIZADORES, limite_bytes, logo
from .auditoria import registrar
from .busca import perfis_publicos
from .contas import painel_required
from .documentos_editaveis import LIMITE_BYTES as LIMITE_EDITAVEL, documento_editavel
from .models import ArquivoMidia, Autor, DestaqueHome, PaginaInstitucional, Publicacao
from .permissoes import GRUPO_AUTOR, GRUPO_REVISOR, tem_papel
from .paginacao import pagina_de
from .siteconfig import site_do_request

Tipo = ArquivoMidia.Tipo
Situacao = ArquivoMidia.Situacao


def midias_no_texto(arquivos, *, publica=True, arquivos_pdf=None):
    resultado = {}
    for arquivo in arquivos:
        if arquivo.confidencial or (publica and arquivo.situacao != Situacao.APROVADA):
            continue
        pk = str(arquivo.pk)
        url = reverse("editorial:midia_publica" if publica else "editorial:midia_visualizar", args=[arquivo.pk])
        if arquivo.tipo == Tipo.IMAGEM:
            if arquivos_pdf is not None:
                url = "ownpaper:midia:" + pk
                arquivos_pdf[url] = _storage().path(arquivo.nome_arquivo)
            html = format_html('<img src="{}" alt="{}">', url, arquivo.titulo)
        elif arquivo.tipo == Tipo.VIDEO and arquivos_pdf is None:
            html = format_html('<video controls preload="metadata" src="{}" aria-label="{}"></video>', url, arquivo.titulo)
        else:
            html = format_html('<a href="{}">{}</a>', url, arquivo.titulo)
        resultado[pk] = html
    return resultado


class EnviarMidiaForm(forms.Form):
    titulo = forms.CharField(label="Título", max_length=255)
    tipo = forms.ChoiceField(label="Tipo de arquivo", choices=Tipo.choices)
    arquivo = forms.FileField(label="Arquivo")

    def clean(self):
        dados = super().clean()
        tipo = dados.get("tipo")
        arquivo = dados.get("arquivo")
        if arquivo and tipo and arquivo.size > limite_bytes(tipo):
            self.add_error("arquivo", f"O arquivo deve ter até {limite_bytes(tipo) // (1024 * 1024)} MB.")
        return dados


class DecisaoMidiaForm(forms.Form):
    observacao = forms.CharField(label="Observação", required=False, max_length=1500, widget=forms.Textarea(attrs={"rows": 3}))


def _storage():
    return FileSystemStorage(
        location=settings.OWNPAPER_NATIVE_MEDIA_ROOT, file_permissions_mode=0o600, directory_permissions_mode=0o700,
    )


@contextmanager
def preparar_midia(arquivo, tipo, *, modo_logo=None, editavel=False, preservar_revisao=False):
    ext = Path(arquivo.name).suffix.lower().lstrip(".")
    limite = LIMITE_EDITAVEL if editavel else limite_bytes(tipo)
    with TemporaryDirectory(prefix="ownpaper-midia-") as pasta:
        entrada = Path(pasta) / "origem"
        saida = Path(pasta) / "sanitizado"
        tamanho = 0
        with entrada.open("wb") as destino:
            for trecho in arquivo.chunks():
                tamanho += len(trecho)
                if tamanho > limite:
                    raise ValidationError(f"O arquivo deve ter até {limite // (1024 * 1024)} MB.")
                destino.write(trecho)
        if not tamanho:
            raise ValidationError("Arquivo vazio.")
        with entrada.open("rb") as origem:
            verificar_fluxo(origem)
        if modo_logo is not None:
            extensao, content_type = logo(entrada, saida, ext, adaptavel=modo_logo == "adaptavel")
        elif editavel:
            extensao, content_type = documento_editavel(entrada, saida, ext, preservar_revisao=preservar_revisao)
        else:
            extensao, content_type = SANITIZADORES[tipo](entrada, saida, ext)
        tamanho_final = saida.stat().st_size
        if not tamanho_final or tamanho_final > limite:
            raise ValidationError("O arquivo regravado excede o limite permitido.")
        with saida.open("rb") as origem:
            sha = hashlib.file_digest(origem, "sha256").hexdigest()
            origem.seek(0)
            yield File(origem), extensao, {"content_type": content_type, "tamanho": tamanho_final, "sha256": sha}


def receber(usuario, arquivo, titulo, tipo, *, confidencial=False, modo_logo=None, editavel=False, preservar_revisao=False):
    if editavel and (tipo != Tipo.DOCUMENTO or not confidencial):
        raise ValueError("Documentos editáveis de submissão exigem armazenamento privado.")
    with preparar_midia(arquivo, tipo, modo_logo=modo_logo, editavel=editavel, preservar_revisao=preservar_revisao) as (origem, extensao, metadados):
        midia = ArquivoMidia(titulo=titulo, autor=usuario, tipo=tipo, confidencial=confidencial, **metadados)
        storage = _storage()
        midia.nome_arquivo = storage.save(f"{midia.pk}.{extensao}", origem)
        try:
            with transaction.atomic():
                midia.save(force_insert=True)
                registrar("midia_recebida", usuario=usuario, alvo=midia)
        except BaseException:
            storage.delete(midia.nome_arquivo)
            raise
    return midia


def _midias_visiveis(user):
    biblioteca = ArquivoMidia.objects.filter(confidencial=False)
    if tem_papel(user, GRUPO_REVISOR):
        return biblioteca
    if tem_papel(user, GRUPO_AUTOR):
        return biblioteca.filter(Q(autor=user) | Q(situacao=Situacao.APROVADA))
    raise PermissionDenied


@painel_required
@require_safe
def lista(request):
    midias = _midias_visiveis(request.user)
    termo = request.GET.get("q", "").strip()[:150]
    if termo:
        midias = midias.filter(titulo__icontains=termo)
    filtro = request.GET.get("situacao")
    if filtro in Situacao.values:
        midias = midias.filter(situacao=filtro)
    return render(request, "editorial/midias.html", {
        "pagina": pagina_de(request, midias),
        "pode_enviar": tem_papel(request.user, GRUPO_AUTOR),
        "situacoes": Situacao.choices,
        "filtro": filtro,
        "termo": termo,
    })


@painel_required
@require_http_methods(["GET", "POST"])
def enviar(request):
    if not tem_papel(request.user, GRUPO_AUTOR):
        raise PermissionDenied
    form = EnviarMidiaForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            midia = receber(request.user, **form.cleaned_data)
        except ValidationError as erro:
            form.add_error("arquivo", erro)
        else:
            messages.success(request, "Arquivo recebido e enviado para avaliação.")
            return redirect("editorial:midia_detalhe", pk=midia.pk)
    return render(request, "editorial/midia_editar.html", {"form": form})


@transaction.atomic
def _decidir(pk, revisor, acao, observacao):
    midia = get_object_or_404(ArquivoMidia.objects.select_for_update(), pk=pk)
    if midia.situacao != Situacao.PENDENTE:
        raise ValidationError("O arquivo já recebeu uma decisão.")
    if midia.autor_id == revisor.pk and not revisor.is_superuser:
        raise PermissionDenied
    if acao == "rejeitar" and not observacao.strip():
        raise ValidationError("Registre o motivo da rejeição.")
    midia.situacao = Situacao.APROVADA if acao == "aprovar" else Situacao.REJEITADA
    midia.decidida_por = revisor
    midia.decidida_em = timezone.now()
    midia.observacao = observacao
    midia.save(update_fields=["situacao", "decidida_por", "decidida_em", "observacao"])
    registrar(f"midia_{midia.situacao}", usuario=revisor, alvo=midia)


@painel_required
@require_http_methods(["GET", "POST"])
def detalhe(request, pk):
    midia = get_object_or_404(_midias_visiveis(request.user).select_related("autor", "decidida_por"), pk=pk)
    form = DecisaoMidiaForm(request.POST or None)
    pode_decidir = tem_papel(request.user, GRUPO_REVISOR) and (
        request.user.is_superuser or midia.autor_id != request.user.pk
    )
    if request.method == "POST":
        acao = request.POST.get("acao")
        if not pode_decidir or acao not in {"aprovar", "rejeitar"}:
            raise PermissionDenied
        if form.is_valid():
            try:
                _decidir(pk, request.user, acao, form.cleaned_data["observacao"])
            except ValidationError as erro:
                form.add_error(None, erro)
            else:
                messages.success(request, "Decisão registrada.")
                return redirect("editorial:midia_detalhe", pk=pk)
    return render(request, "editorial/midia_detalhe.html", {
        "midia": midia,
        "form": form,
        "pode_decidir": pode_decidir and midia.situacao == Situacao.PENDENTE,
    })


def _intervalo(range_header, tamanho):
    match = re.fullmatch(r"bytes=(\d{1,15})?-(\d{1,15})?", range_header)
    if not match or not any(match.groups()):
        return None
    antes, depois = match.groups()
    if antes is None:
        inicio = max(0, tamanho - int(depois))
        fim = tamanho - 1
    else:
        inicio = int(antes)
        fim = min(tamanho - 1, int(depois)) if depois is not None else tamanho - 1
    return (inicio, fim) if 0 <= inicio <= fim < tamanho else None


def _bytes(inicio, fim, arquivo):
    with arquivo:
        arquivo.seek(inicio)
        faltam = fim - inicio + 1
        while faltam:
            bloco = arquivo.read(min(65536, faltam))
            if not bloco:
                break
            yield bloco
            faltam -= len(bloco)


def _responder_arquivo(request, midia, *, baixar=False, nome=None):
    try:
        arquivo = _storage().open(midia.nome_arquivo, "rb")
    except FileNotFoundError:
        raise Http404 from None
    intervalo = request.headers.get("Range")
    video = midia.tipo == Tipo.VIDEO
    if intervalo and video and request.method == "GET":
        limites = _intervalo(intervalo, midia.tamanho)
        if limites is None:
            arquivo.close()
            return HttpResponse(status=416, headers={"Content-Range": f"bytes */{midia.tamanho}"})
        inicio, fim = limites
        resposta = StreamingHttpResponse(_bytes(inicio, fim, arquivo), status=206, content_type=midia.content_type)
        resposta.headers["Content-Range"] = f"bytes {inicio}-{fim}/{midia.tamanho}"
        resposta.headers["Content-Length"] = str(fim - inicio + 1)
    else:
        resposta = FileResponse(arquivo, content_type=midia.content_type, filename=nome or midia.nome_arquivo, as_attachment=baixar)
    if video:
        resposta.headers["Accept-Ranges"] = "bytes"
    resposta.headers["X-Content-Type-Options"] = "nosniff"
    return resposta


@painel_required
@require_safe
def visualizar(request, pk):
    midia = get_object_or_404(_midias_visiveis(request.user), pk=pk)
    return _responder_arquivo(request, midia)


@require_safe
def publica(request, pk):
    midia = get_object_or_404(ArquivoMidia, pk=pk, situacao=Situacao.APROVADA, confidencial=False)
    referenciada = Publicacao.objects.filter(
        Q(versao_publica__imagem_capa=midia) | Q(versao_publica__anexos=midia),
    ).exists()
    if not (
        referenciada or PaginaInstitucional.objects.filter(versao_publica__imagem_capa=midia).exists()
        or perfis_publicos(Publicacao.objects.filter(versao_publica__isnull=False)).filter(foto=midia).exists()
    ):
        site = site_do_request(request)
        if midia in site.logos.values():
            return _responder_arquivo(request, midia)
        config = site.configuracao
        if not config or not config.home_carrossel:
            raise Http404
        usada_no_carrossel = config.itens_home.filter(
            tipo=DestaqueHome.Tipo.CARROSSEL, publicacao__versao_publica__isnull=False,
            ordem__lt=config.home_carrossel_quantidade, imagem=midia,
        ).exists()
        if not usada_no_carrossel:
            raise Http404
    return _responder_arquivo(request, midia)
