import base64
import hashlib
import json
import re
import shutil
import zipfile
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib import request
from urllib.parse import quote, urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.db import connection, transaction
from django.utils import timezone

from .auditoria import registrar
from .models import ArquivoMidia, Backup

FORMATO = "ownpaper-native-backup-v1"
CAMINHO_MIDIA = re.compile(r"midia/[0-9a-f-]{36}\.(?:jpg|png|webp|pdf|mp4|webm)")


class _SemRedirecionamento(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _sha(arquivo):
    with arquivo.open("rb") as entrada:
        return hashlib.file_digest(entrada, "sha256").hexdigest()


def _copiar_externo(path):
    origem = settings.OWNPAPER_BACKUP_WEBDAV_URL
    if not origem:
        return False
    url = urlsplit(origem)
    if url.scheme != "https" or not url.hostname or any((url.username, url.password, url.query, url.fragment)):
        raise ValidationError("Configure uma URL HTTPS válida para WebDAV.")
    credencial = f"{settings.OWNPAPER_BACKUP_WEBDAV_USER}:{settings.OWNPAPER_BACKUP_WEBDAV_PASSWORD}"
    auth = base64.b64encode(credencial.encode("utf-8")).decode("ascii")
    destino = origem + "/" + quote(path.name)
    with path.open("rb") as arquivo:
        requisicao = request.Request(destino, data=arquivo, method="PUT", headers={
            "Authorization": f"Basic {auth}", "Content-Type": "application/zip",
            "Content-Length": str(path.stat().st_size),
        })
        with request.build_opener(_SemRedirecionamento()).open(requisicao, timeout=180):
            return True


def _gerar_dump(destino, inclui_midia):
    em_transacao = connection.in_atomic_block
    with transaction.atomic():
        if connection.vendor == "postgresql" and not em_transacao:
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        call_command(
            "dumpdata", format="ownpaper_json", exclude=["contenttypes", "auth.permission", "editorial.backup"],
            use_natural_foreign_keys=True, use_natural_primary_keys=False,
            use_base_manager=True, output=str(destino), verbosity=0,
        )
        return list(ArquivoMidia.objects.values_list("nome_arquivo", flat=True)) if inclui_midia else []


def _criar_pacote(backup):
    raiz = settings.OWNPAPER_NATIVE_BACKUP_ROOT
    raiz.mkdir(mode=0o700, parents=True, exist_ok=True)
    destino = raiz / backup.nome_arquivo
    with TemporaryDirectory(prefix="ownpaper-backup-", dir=raiz) as temporario:
        pasta = Path(temporario)
        dump = pasta / "dados.json"
        pacote = pasta / "arquivo.zip"
        midias = _gerar_dump(dump, backup.inclui_midia)
        manifesto = {"formato": FORMATO, "inclui_midia": backup.inclui_midia, "sha256": {}}
        with zipfile.ZipFile(pacote, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=4) as zipado:
            zipado.write(dump, "dados.json")
            manifesto["sha256"]["dados.json"] = _sha(dump)
            for nome in midias:
                membro = "midia/" + nome
                if not CAMINHO_MIDIA.fullmatch(membro):
                    raise ValidationError("O backup encontrou um nome de mídia incompatível.")
                origem = settings.OWNPAPER_NATIVE_MEDIA_ROOT / nome
                if not origem.is_file() or origem.is_symlink():
                    raise ValidationError("O backup encontrou um arquivo de mídia ausente ou inválido.")
                zipado.write(origem, membro)
                manifesto["sha256"][membro] = _sha(origem)
            zipado.writestr("manifesto.json", json.dumps(manifesto, sort_keys=True))
        pacote.chmod(0o600)
        pacote.replace(destino)
    return destino


@transaction.atomic
def _pegar_pendente():
    fila = Backup.objects.filter(situacao=Backup.Situacao.PENDENTE).order_by("criado_em", "pk")
    item = fila.select_for_update(skip_locked=connection.features.has_select_for_update_skip_locked).first()
    if item is not None:
        item.situacao = Backup.Situacao.EXECUTANDO
        item.save(update_fields=["situacao"])
    return item


@transaction.atomic
def _concluir(item, falhou=False):
    item.situacao = Backup.Situacao.FALHOU if falhou else Backup.Situacao.CONCLUIDO
    item.concluido_em = timezone.now()
    item.save(update_fields=["situacao", "concluido_em", "tamanho", "sha256", "copia_externa", "erro"])
    registrar("backup_falhou" if falhou else "backup_concluido", usuario=item.solicitante, alvo=item)


def processar(limite=5):
    for _ in range(limite):
        item = _pegar_pendente()
        if item is None:
            break
        try:
            caminho = _criar_pacote(item)
            item.tamanho = caminho.stat().st_size
            item.sha256 = _sha(caminho)
        except (OSError, CommandError, ValidationError, zipfile.BadZipFile) as erro:
            item.erro = f"Falha ao criar o arquivo ({type(erro).__name__})."
            _concluir(item, falhou=True)
            continue
        try:
            item.copia_externa = _copiar_externo(caminho)
        except (OSError, ValidationError, ValueError) as erro:
            item.erro = f"Arquivo local disponível. Erro na cópia externa ({type(erro).__name__})."
        _concluir(item)


def agendar():
    if not settings.OWNPAPER_BACKUP_AGENDADO:
        return None
    agora = timezone.localdate()
    item, _ = Backup.objects.get_or_create(data_agendada=agora)
    return item


def limpar_antigos():
    limite = timezone.now() - timedelta(days=settings.OWNPAPER_BACKUP_RETENCAO_DIAS)
    antigos = Backup.objects.filter(
        situacao=Backup.Situacao.CONCLUIDO, concluido_em__lt=limite, tamanho__gt=0,
    )
    for item in antigos.iterator():
        raiz = settings.OWNPAPER_NATIVE_BACKUP_ROOT
        (raiz / item.nome_arquivo).unlink(missing_ok=True)
        Backup.objects.filter(pk=item.pk).update(tamanho=0)


def _manifesto(pacote):
    infos = {item.filename: item for item in pacote.infolist()}
    if len(infos) != len(pacote.infolist()) or "manifesto.json" not in infos:
        raise ValidationError("O arquivo contém nomes duplicados ou está sem manifesto.")
    info = infos.pop("manifesto.json")
    if info.file_size > 100 * 1024 * 1024:
        raise ValidationError("O manifesto excede o limite permitido.")
    dados = json.loads(pacote.read(info))
    if (
        not isinstance(dados, dict) or dados.get("formato") != FORMATO
        or not isinstance(dados.get("sha256"), dict) or set(dados["sha256"]) != set(infos)
    ):
        raise ValidationError("A estrutura do pacote não corresponde ao manifesto.")
    if "dados.json" not in infos:
        raise ValidationError("O pacote está sem os dados.")
    for membro in infos:
        if membro != "dados.json" and not CAMINHO_MIDIA.fullmatch(membro):
            raise ValidationError("O pacote contém um caminho não permitido.")
        with pacote.open(membro) as arquivo:
            atual = hashlib.file_digest(arquivo, "sha256").hexdigest()
        if atual != dados["sha256"][membro]:
            raise ValidationError("A integridade do conteúdo não corresponde ao manifesto.")
    return dados


def validar(caminho, checksum=""):
    if checksum and _sha(caminho) != checksum:
        raise ValidationError("O SHA-256 do pacote diverge do valor esperado.")
    with zipfile.ZipFile(caminho) as pacote:
        return _manifesto(pacote)


def preparar_restauracao(caminho, destino, checksum=""):
    if checksum and _sha(caminho) != checksum:
        raise ValidationError("O SHA-256 do pacote diverge do valor esperado.")
    with zipfile.ZipFile(caminho) as pacote:
        dados = _manifesto(pacote)
        destino.mkdir(mode=0o700, exist_ok=False)
        try:
            for membro in dados["sha256"]:
                saida = destino / membro
                saida.parent.mkdir(mode=0o700, exist_ok=True)
                with pacote.open(membro) as origem, saida.open("xb") as arquivo:
                    saida.chmod(0o600)
                    shutil.copyfileobj(origem, arquivo)
        except BaseException:
            shutil.rmtree(destino)
            raise
    return dados
