import hashlib
import re
import shutil
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from wagtail.documents import get_document_model
from wagtail.images import get_image_model

from config.arquivo_migracao import gravar_privado, id_midia_legada
from conteudo.models import Autor, MidiaPendente


def _copiar(pasta, campo, pk, origem, **dados):
    extensao = Path(campo.name).suffix.lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,8}", extensao):
        raise CommandError(f"A mídia {origem} {pk} não tem uma extensão válida.")
    uid = id_midia_legada(origem, pk)
    nome = f"{uid}{extensao}"
    try:
        with campo.storage.open(campo.name, "rb") as arquivo, (pasta / nome).open("xb+") as destino:
            (pasta / nome).chmod(0o600)
            shutil.copyfileobj(arquivo, destino)
            destino.seek(0)
            sha256 = hashlib.file_digest(destino, "sha256").hexdigest()
    except OSError:
        raise CommandError(f"Não foi possível copiar a mídia {origem} {pk}.") from None
    return {"id": uid, "arquivo": nome, "sha256": sha256, **dados}


def _listar(pasta):
    for tipo, modelo in (("imagem", get_image_model()), ("documento", get_document_model())):
        for item in modelo.objects.order_by("pk").iterator():
            yield _copiar(
                pasta, item.file, item.pk, tipo, titulo=item.title, tipo=tipo,
                situacao="aprovada", autor_id=item.uploaded_by_user_id, enviada_em=item.created_at,
            )
    estados = {"pendente": "pendente", "aprovado": "aprovada", "rejeitado": "rejeitada"}
    for item in MidiaPendente.objects.order_by("pk").iterator():
        yield _copiar(
            pasta, item.video_aprovado or item.arquivo, item.pk, "pendente", titulo=item.titulo,
            tipo=item.tipo, situacao=estados[item.status], autor_id=item.criado_por_id,
            enviada_em=item.criado_em, decidida_por_id=item.revisado_por_id, decidida_em=item.revisado_em,
            observacao=item.observacao,
        )


class Command(BaseCommand):
    help = "Exporta os arquivos e o histórico da biblioteca de mídia para uma pasta privada nova."

    def add_arguments(self, parser):
        parser.add_argument("pasta", type=Path)

    def handle(self, *args, **options):
        pasta = options["pasta"]
        try:
            pasta.mkdir(mode=0o700)
        except OSError:
            raise CommandError("Informe o caminho de uma nova pasta privada para exportação.") from None
        try:
            with transaction.atomic():
                if connection.vendor == "postgresql":
                    with connection.cursor() as cursor:
                        cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                arquivos = list(_listar(pasta))
                fotos = {
                    pk: id_midia_legada("imagem", foto_id)
                    for pk, foto_id in Autor.objects.exclude(foto=None).values_list("pk", "foto_id")
                }
            gravar_privado(pasta / "manifesto.json", {"formato": "ownpaper-midias-v1", "arquivos": arquivos, "fotos": fotos})
        except BaseException:
            shutil.rmtree(pasta)
            raise
        self.stdout.write(f"Mídias exportadas: {len(arquivos)}.")
