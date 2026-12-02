from base64 import b64encode
from io import BytesIO
from pathlib import Path

import qrcode
from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.template.loader import render_to_string
from django.views.decorators.http import require_safe
from qrcode.image.pil import PilImage
from xhtml2pdf import pisa

from .complementos import renderizar
from .html import sanitizar_html
from .idiomas import selecionar_idioma
from .midias import _storage, midias_no_texto
from .models import ArquivoMidia
from .views import publicacoes_publicas


def _qr(url):
    arquivo = BytesIO()
    qrcode.make(url, image_factory=PilImage).save(arquivo)
    return "data:image/png;base64," + b64encode(arquivo.getvalue()).decode("ascii")


@require_safe
def publicacao_pdf(request, pk):
    item = get_object_or_404(publicacoes_publicas(), pk=pk)
    versao, idioma = selecionar_idioma(item.versao_publica, request.GET.get("idioma"))
    url = settings.PUBLIC_BASE_URL + item.get_absolute_url()
    if idioma["idioma_atual"] != "pt-br":
        url += f'?idioma={idioma["idioma_atual"]}'
    qr = _qr(url)
    capa = versao.imagem_capa
    capa_aprovada = capa is not None and capa.situacao == ArquivoMidia.Situacao.APROVADA and not capa.confidencial
    capa_arquivo = _storage().path(capa.nome_arquivo) if capa_aprovada else None
    arquivos_pdf = {}
    midias = midias_no_texto(versao.anexos.all(), arquivos_pdf=arquivos_pdf)

    def resolver(midia, _):
        if midia == qr:
            return midia
        if midia == "ownpaper:capa" and capa_arquivo:
            return capa_arquivo
        if midia in arquivos_pdf:
            return arquivos_pdf[midia]
        raise ValueError("Mídia de PDF não permitida.")

    html = render_to_string("editorial/publicacao_pdf.html", {
        **idioma, "publicacao": item, "versao": versao, "url_publica": url, "qr": qr, "capa": capa_aprovada,
        **renderizar(versao.corpo, versao.complementos, midias=midias),
        "resumo": sanitizar_html(versao.resumo),
    }, request=request)
    resultado = BytesIO()
    caminho_base = Path(settings.OWNPAPER_NATIVE_MEDIA_ROOT).resolve() / "publicacao.html"
    if pisa.CreatePDF(html, dest=resultado, path=str(caminho_base), link_callback=resolver).err:
        return HttpResponse("Não foi possível gerar o PDF.", status=500, content_type="text/plain")
    return HttpResponse(resultado.getvalue(), content_type="application/pdf", headers={
        "Content-Disposition": f'inline; filename="publicacao-{item.pk}.pdf"',
    })
