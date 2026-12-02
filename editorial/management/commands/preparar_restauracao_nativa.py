from pathlib import Path
from zipfile import BadZipFile

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from editorial.backups import preparar_restauracao, validar


class Command(BaseCommand):
    help = "Valida um backup e, opcionalmente, extrai seus dados em uma pasta nova."

    def add_arguments(self, parser):
        parser.add_argument("arquivo", type=Path)
        parser.add_argument("--destino", type=Path)
        parser.add_argument("--sha256", default="")

    def handle(self, *args, **options):
        arquivo, destino, sha = (options[chave] for chave in ("arquivo", "destino", "sha256"))
        try:
            dados = preparar_restauracao(arquivo, destino, sha) if destino else validar(arquivo, sha)
        except ValidationError as erro:
            raise CommandError(" ".join(erro.messages)) from None
        except (ValueError, OSError, BadZipFile, RuntimeError):
            raise CommandError("Arquivo inválido ou destino indisponível.") from None
        self.stdout.write(f"Backup válido. Arquivos conferidos: {len(dados['sha256'])}.")
