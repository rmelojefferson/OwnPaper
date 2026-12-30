from base64 import b64encode
from io import BytesIO
from pathlib import Path

import qrcode
from html5lib import parseFragment, serialize
from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.template.loader import render_to_string
from django.views.decorators.http import require_safe
from qrcode.image.pil import PilImage
from xhtml2pdf import pisa

from .autoria import creditos_autoria
from .complementos import renderizar
from .idiomas import selecionar_idioma
from .limites import limitar_exportacao_publica
from .midias import _storage, midias_no_texto
from .models import ArquivoMidia, ConfiguracaoSite
from .siteconfig import site_do_request
from .views import publicacoes_publicas


def _qr(url):
    arquivo = BytesIO()
    qrcode.make(url, image_factory=PilImage).save(arquivo)
    return "data:image/png;base64," + b64encode(arquivo.getvalue()).decode("ascii")


def _tabelas_pdf(html):
    if "<table" not in html:
        return html
    documento = parseFragment(html, namespaceHTMLElements=False)
    for tabela in documento.iter("table"):
        tabela.set("width", "100%")
        cabecalho = tabela.findall("thead/tr")
        if not cabecalho:
            for linha in tabela.findall("tbody/tr"):
                if not len(linha) or any(celula.tag != "th" for celula in linha):
                    break
                cabecalho.append(linha)
        if cabecalho:
            tabela.set("repeat", str(len(cabecalho)))
    return serialize(documento, omit_optional_tags=False, quote_attr_values="always")


@require_safe
def publicacao_pdf(request, pk):
    item = get_object_or_404(publicacoes_publicas(), pk=pk)
    bloqueio = limitar_exportacao_publica(request, "exportacao_pdf", 30)
    if bloqueio is not None:
        return bloqueio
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
    layout = site_do_request(request).configuracao or ConfiguracaoSite()
    largura_mm, altura_mm = (215.9, 279.4) if layout.pdf_papel == ConfiguracaoSite.PapelPDF.CARTA else (210, 297)
    if layout.pdf_orientacao == ConfiguracaoSite.OrientacaoPDF.PAISAGEM:
        largura_mm = altura_mm
    largura_capa = int((largura_mm - 2 * layout.pdf_margem_horizontal) * 96 / 25.4)

    def resolver(midia, _):
        if midia == qr:
            return midia
        if midia == "ownpaper:capa" and capa_arquivo:
            return capa_arquivo
        if midia in arquivos_pdf:
            return arquivos_pdf[midia]
        raise ValueError("Mídia de PDF não permitida.")

    conteudo = renderizar(versao.corpo, versao.complementos, resumo=versao.resumo, midias=midias)
    for parte in ("resumo", "corpo"):
        conteudo[parte] = _tabelas_pdf(conteudo[parte])
    for complemento in conteudo["complementos"]:
        complemento["texto_html"] = _tabelas_pdf(complemento["texto_html"])
    html = render_to_string("editorial/publicacao_pdf.html", {
        **idioma, **conteudo, "publicacao": item, "versao": versao, "url_publica": url, "qr": qr,
        "creditos_autoria": creditos_autoria(item, versao),
        "capa": capa_aprovada, "layout": layout, "largura_capa": min(510, largura_capa),
    }, request=request)
    resultado = BytesIO()
    caminho_base = Path(settings.OWNPAPER_NATIVE_MEDIA_ROOT).resolve() / "publicacao.html"
    if pisa.CreatePDF(html, dest=resultado, path=str(caminho_base), link_callback=resolver).err:
        return HttpResponse("Não foi possível gerar o PDF.", status=500, content_type="text/plain")
    return HttpResponse(resultado.getvalue(), content_type="application/pdf", headers={
        "Content-Disposition": f'inline; filename="publicacao-{item.pk}.pdf"',
    })
