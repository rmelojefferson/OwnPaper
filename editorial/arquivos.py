import io
import json
import subprocess
from functools import lru_cache

from django.conf import settings
from django.core.exceptions import ValidationError
from PIL import Image, ImageOps, UnidentifiedImageError
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError


FORMATOS_IMAGEM = {
    "JPEG": ({"jpg", "jpeg"}, "jpg", "image/jpeg"),
    "PNG": ({"png"}, "png", "image/png"),
    "WEBP": ({"webp"}, "webp", "image/webp"),
}
LIMITE_PIXELS_IMAGEM = 35_000_000
FORMATOS_VIDEO = {
    "mp4": ("mov", "mp4", "video/mp4"),
    "webm": ("matroska", "webm", "video/webm"),
}
CHAVES_PDF_BLOQUEADAS = {
    b"/JavaScript", b"/JS", b"/OpenAction", b"/AA", b"/AcroForm",
    b"/RichMedia", b"/Launch", b"/EmbeddedFile", b"/EmbeddedFiles", b"/XFA",
}


def limite_bytes(tipo):
    mb = settings.OWNPAPER_VIDEO_MAX_MB if tipo == "video" else 25
    return mb * 1024 * 1024


def imagem(entrada, saida, extensao):
    try:
        with Image.open(entrada) as origem:
            formato = origem.format
            if formato not in FORMATOS_IMAGEM or extensao not in FORMATOS_IMAGEM[formato][0]:
                raise ValidationError("Formato de imagem inválido. Use JPG, PNG ou WebP.")
            if origem.width * origem.height > LIMITE_PIXELS_IMAGEM or getattr(origem, "n_frames", 1) != 1:
                raise ValidationError("A imagem excede o limite de pixels ou contém animação.")
            orientada = ImageOps.exif_transpose(origem)
            alfa = formato != "JPEG" and ("A" in orientada.getbands() or "transparency" in orientada.info)
            sa = orientada.convert("RGBA" if alfa else "RGB")
            sa.info.clear()
            opcoes = {"compress_level": 3} if formato == "PNG" else {"quality": 90}
            sa.save(saida, format=formato, **opcoes)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as erro:
        raise ValidationError("Não foi possível validar a imagem.") from erro
    _, extensao_final, mime = FORMATOS_IMAGEM[formato]
    return extensao_final, mime


@lru_cache(maxsize=32)
def previa_imagem(caminho):
    # Cada arquivo recebido tem um caminho único e conteúdo imutável.
    try:
        with Image.open(caminho, formats=tuple(FORMATOS_IMAGEM)) as origem:
            if origem.width * origem.height > LIMITE_PIXELS_IMAGEM:
                raise ValueError("A imagem excede o limite de pixels.")
            origem.thumbnail((1024, 1024))
            buffer = io.BytesIO()
            origem.save(buffer, format="WEBP", quality=78, method=1)
        return buffer.getvalue()
    except Image.DecompressionBombError as erro:
        raise ValueError("A imagem excede o limite de pixels.") from erro


def validar_mascara(caminho):
    try:
        with Image.open(caminho) as origem:
            if origem.format == "PNG" and origem.width * origem.height <= 35_000_000:
                minimo, maximo = origem.convert("RGBA").getchannel("A").getextrema()
                if minimo == 0 and maximo > 0:
                    return
    except (OSError, Image.DecompressionBombError):
        pass
    raise ValidationError("Para adaptar a cor, use um logo com fundo transparente.")


def logo(entrada, saida, extensao, *, adaptavel=False):
    if extensao == "svg":
        if entrada.stat().st_size > 1024 * 1024:
            raise ValidationError("O SVG deve ter até 1 MB.")
        try:
            vetor = entrada.read_text(encoding="utf-8-sig")
            if "<!DOCTYPE" in vetor:
                raise ValidationError("O SVG deve ser autocontido e sem declarações de entidades.")
            with saida.open("wb") as destino:
                # A entrada padrão deixa a origem sem URL base para carregar arquivos externos.
                subprocess.run(["rsvg-convert", "--width", "800", "--height", "800", "--keep-aspect-ratio"],
                               input=vetor.encode(), stdout=destino, stderr=subprocess.DEVNULL, timeout=6, check=True)
        except (UnicodeError, OSError, subprocess.SubprocessError) as erro:
            raise ValidationError("Não foi possível converter o SVG. Exporte o logo ou envie um PNG.") from erro
        resultado = "png", "image/png"
    else:
        resultado = imagem(entrada, saida, extensao)
    if adaptavel:
        validar_mascara(saida)
    return resultado


def pdf(entrada, saida, extensao):
    bruto = entrada.read_bytes()
    if extensao != "pdf" or not bruto.startswith(b"%PDF-"):
        raise ValidationError("Selecione um documento PDF válido.")
    if any(token in bruto for token in CHAVES_PDF_BLOQUEADAS):
        raise ValidationError("PDF com recursos ativos ou anexos.")
    try:
        reader = PdfReader(io.BytesIO(bruto), strict=False)
        if reader.is_encrypted:
            raise ValidationError("PDF criptografado.")
        if any(chave.decode("ascii") in reader.root_object for chave in CHAVES_PDF_BLOQUEADAS):
            raise ValidationError("PDF com recursos ativos ou anexos.")
        if not 1 <= len(reader.pages) <= 1_000:
            raise ValidationError("O PDF deve ter de 1 a 1.000 páginas.")
        writer = PdfWriter()
        for pagina in reader.pages:
            writer.add_page(pagina, excluded_keys=("/Annots", "/AA", "/Metadata", "/PieceInfo"))
        writer.add_metadata({"/Producer": "OwnPaper"})
        writer.write(saida)
    except (PdfReadError, ValueError, OSError, RecursionError) as erro:
        raise ValidationError("Não foi possível validar o PDF.") from erro
    if any(token in saida.read_bytes() for token in CHAVES_PDF_BLOQUEADAS):
        raise ValidationError("O PDF regravado ainda contém recursos ativos.")
    return "pdf", "application/pdf"


def _executar(args, timeout):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=True)
    except (OSError, subprocess.SubprocessError) as erro:
        raise ValidationError("Não foi possível processar o vídeo.") from erro


def _verificar_video(caminho, formato):
    resultado = _executar([
        "ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-f", formato,
        "-show_entries", "stream=codec_name,codec_type,width,height:stream_disposition=attached_pic",
        "-of", "json", str(caminho),
    ], 30)
    try:
        streams = json.loads(resultado.stdout)["streams"]
    except (ValueError, KeyError) as erro:
        raise ValidationError("Não foi possível ler as trilhas do vídeo.") from erro
    videos = [stream for stream in streams if stream.get("codec_type") == "video"]
    if len(videos) != 1:
        raise ValidationError("O arquivo deve ter uma trilha de vídeo.")
    video = videos[0]
    if (
        video.get("codec_name") not in {"h264", "vp8", "vp9", "av1"}
        or video.get("disposition", {}).get("attached_pic")
        or video.get("width", 0) > 4096 or video.get("height", 0) > 2160
    ):
        raise ValidationError("Codec ou dimensões do vídeo inválidos.")
    for stream in streams:
        if stream is video:
            continue
        if stream.get("codec_type") != "audio" or stream.get("codec_name") not in {"aac", "mp3", "opus", "vorbis"}:
            raise ValidationError("O vídeo contém uma trilha incompatível.")


def video(entrada, saida, extensao):
    if extensao not in FORMATOS_VIDEO:
        raise ValidationError("Selecione um vídeo MP4 ou WebM.")
    entrada_formato, saida_formato, mime = FORMATOS_VIDEO[extensao]
    _verificar_video(entrada, entrada_formato)
    comando = [
        "ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe", "-f", entrada_formato,
        "-i", str(entrada), "-map", "0:v:0", "-map", "0:a?", "-map_metadata", "-1",
        "-map_chapters", "-1", "-c", "copy", "-f", saida_formato,
    ]
    if extensao == "mp4":
        comando.extend(["-movflags", "+faststart"])
    _executar([*comando, str(saida)], 120)
    _verificar_video(saida, entrada_formato)
    return extensao, mime


SANITIZADORES = {"imagem": imagem, "documento": pdf, "video": video}
