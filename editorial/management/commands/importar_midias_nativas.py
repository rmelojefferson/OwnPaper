import hashlib
import os
import re
import stat
from pathlib import Path
from uuid import UUID

from django.core.exceptions import ValidationError
from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, connection, transaction

from config.arquivo_migracao import ler_privado
from editorial.arquivos import limite_bytes
from editorial.midias import _storage, preparar_midia
from editorial.models import ArquivoMidia, Autor


def _importar(pasta, registro, storage, escritos):
    uid = UUID(registro["id"])
    nome = registro["arquivo"]
    if not re.fullmatch(rf"{uid}\.[a-z0-9]{{1,8}}", nome):
        raise ValidationError("O manifesto contém um caminho de mídia inválido.")
    tipo = registro["tipo"]
    if tipo not in ArquivoMidia.Tipo.values or registro["situacao"] not in ArquivoMidia.Situacao.values:
        raise ValidationError("O manifesto contém tipo ou situação de mídia inválidos.")
    fd = os.open(pasta / nome, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as origem:
        info = os.fstat(origem.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or not 0 < info.st_size <= limite_bytes(tipo):
            raise ValidationError("O pacote contém uma mídia fora do limite de tamanho ou sem permissão privada.")
        if hashlib.file_digest(origem, "sha256").hexdigest() != registro["sha256"]:
            raise ValidationError("A integridade da mídia não corresponde ao manifesto.")
        origem.seek(0)
        with preparar_midia(File(origem, name=nome), tipo) as (sanitizado, extensao, metadados):
            destino = f"{uid}.{extensao}"
            if storage.exists(destino):
                raise ValidationError("Já existe um arquivo com o nome de destino da mídia.")
            nome_final = storage.save(destino, sanitizado)
            escritos.append(nome_final)
            if nome_final != destino:
                raise ValidationError("A biblioteca mudou durante a importação.")
    ArquivoMidia.objects.create(
        pk=uid, titulo=registro["titulo"], tipo=tipo, situacao=registro["situacao"],
        nome_arquivo=nome_final, autor_id=registro.get("autor_id"), decidida_por_id=registro.get("decidida_por_id"),
        decidida_em=registro.get("decidida_em"), observacao=registro.get("observacao", ""), **metadados,
    )
    ArquivoMidia.objects.filter(pk=uid).update(enviada_em=registro["enviada_em"])


class Command(BaseCommand):
    help = "Confere e importa um pacote privado de mídias para uma biblioteca vazia."

    def add_arguments(self, parser):
        parser.add_argument("pasta", type=Path)

    def handle(self, *args, **options):
        pasta = options["pasta"]
        storage = _storage()
        escritos = []
        try:
            if pasta.is_symlink() or not pasta.is_dir() or pasta.stat().st_mode & 0o077:
                raise ValidationError("A pasta de migração deve ter permissão 0700.")
            manifesto = ler_privado(pasta / "manifesto.json")
            if manifesto.get("formato") != "ownpaper-midias-v1" or not isinstance(manifesto.get("arquivos"), list):
                raise ValidationError("Formato de mídias desconhecido.")
            with transaction.atomic(durable=True):
                if connection.vendor == "postgresql":
                    with connection.cursor() as cursor:
                        tabela = connection.ops.quote_name(ArquivoMidia._meta.db_table)
                        cursor.execute(f"LOCK TABLE {tabela} IN SHARE ROW EXCLUSIVE MODE")
                if ArquivoMidia.objects.exists():
                    raise ValidationError("O destino já contém arquivos de mídia.")
                for registro in manifesto["arquivos"]:
                    _importar(pasta, registro, storage, escritos)
                imagens = ArquivoMidia.objects.filter(tipo=ArquivoMidia.Tipo.IMAGEM, situacao=ArquivoMidia.Situacao.APROVADA)
                for autor_id, foto_id in manifesto.get("fotos", {}).items():
                    if not imagens.filter(pk=foto_id).exists() or not Autor.objects.filter(pk=autor_id).update(foto_id=foto_id):
                        raise ValidationError("A foto ou o perfil do autor está ausente no destino.")
        except BaseException as erro:
            for nome in escritos:
                storage.delete(nome)
            if isinstance(erro, ValidationError):
                raise CommandError(" ".join(erro.messages)) from None
            if isinstance(erro, (OSError, ValueError, TypeError, KeyError, IntegrityError)):
                raise CommandError("Confira o pacote privado e importe as contas antes da mídia.") from None
            raise
        self.stdout.write(f"Mídias importadas: {len(escritos)}.")
