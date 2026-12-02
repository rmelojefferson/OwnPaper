import re

from django.core.exceptions import ValidationError


ROTAS_RESERVADAS = {
    "account", "admin", "apoio", "autores", "busca", "categorias", "contato",
    "django-admin", "documents", "email", "feed", "indexador", "leitor", "media", "midias",
    "newsletter", "preferencias-de-privacidade", "publicacao", "publicacoes", "quiz", "static", "submissoes", "tags",
}


def validar_caminho(caminho):
    caminho = caminho.strip("/")
    if len(caminho) > 255 or not re.fullmatch(r"[-\w]+(?:/[-\w]+)*", caminho):
        raise ValidationError("Use letras, números, hífens e barras no endereço.")
    if caminho.split("/")[0].lower() in ROTAS_RESERVADAS:
        raise ValidationError("Este endereço é reservado.")
    return caminho
