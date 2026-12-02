import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.core.management import CommandError, call_command
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from PIL import Image

from config.arquivo_migracao import gravar_privado

from .models import ArquivoMidia


class ImportacaoMidiasTests(TransactionTestCase):
    def test_lote_com_hash_invalido_reverte_banco_e_arquivos(self):
        with TemporaryDirectory() as temporario:
            pasta = Path(temporario) / "exportacao"
            pasta.mkdir(mode=0o700)
            destino = Path(temporario) / "nativa"

            def imagem(cor):
                identificador = str(uuid4())
                arquivo = pasta / f"{identificador}.png"
                Image.new("RGB", (12, 8), cor).save(arquivo)
                arquivo.chmod(0o600)
                return {
                    "id": identificador, "arquivo": arquivo.name, "situacao": "aprovada", "tipo": "imagem",
                    "titulo": cor, "enviada_em": timezone.now(), "sha256": hashlib.sha256(arquivo.read_bytes()).hexdigest(),
                }

            gravar_privado(pasta / "manifesto.json", {
                "formato": "ownpaper-midias-v1", "arquivos": [imagem("blue"), {**imagem("red"), "sha256": "0" * 64}],
            })
            with override_settings(OWNPAPER_NATIVE_MEDIA_ROOT=destino, OWNPAPER_CLAMAV_ENABLED=False):
                with self.assertRaisesMessage(CommandError, "A integridade da mídia não corresponde ao manifesto."):
                    call_command("importar_midias_nativas", pasta)
            self.assertFalse(ArquivoMidia.objects.exists())
            self.assertEqual(list(destino.iterdir()), [])
