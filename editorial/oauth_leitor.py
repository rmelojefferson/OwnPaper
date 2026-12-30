import base64
import hashlib
import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from .orcid import normalizar_orcid

PROVEDORES = {
    "google": ("Google", "https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token", "openid email profile"),
    "orcid": ("ORCID", "https://orcid.org/oauth/authorize", "https://orcid.org/oauth/token", "/authenticate"),
}


def provedores_habilitados():
    return {chave: label for chave, (label, *_resto) in PROVEDORES.items()
            if all(settings.OWNPAPER_OAUTH_LEITOR.get(chave, ("", "")))}


def autorizar(provedor, retorno, estado, verificador):
    _, url, _, escopo = PROVEDORES[provedor]
    cliente, _ = settings.OWNPAPER_OAUTH_LEITOR[provedor]
    parametros = {"client_id": cliente, "response_type": "code", "scope": escopo, "redirect_uri": retorno, "state": estado}
    if provedor == "google":
        desafio = hashlib.sha256(verificador.encode()).digest()
        parametros.update(code_challenge=base64.urlsafe_b64encode(desafio).decode().rstrip("="), code_challenge_method="S256")
    return f"{url}?{urlencode(parametros)}"


def _json(url, *, dados=None, headers=None):
    consulta = Request(url, data=urlencode(dados).encode() if dados else None,
                       headers={"Accept": "application/json", **(headers or {})})
    with urlopen(consulta, timeout=6) as resposta:
        objeto = json.loads(resposta.read(262_144))
    if not isinstance(objeto, dict):
        raise ValueError("Resposta inválida do provedor")
    return objeto


def perfil(provedor, codigo, retorno, verificador):
    _, _, url, _ = PROVEDORES[provedor]
    cliente, segredo = settings.OWNPAPER_OAUTH_LEITOR[provedor]
    dados = {"client_id": cliente, "client_secret": segredo, "grant_type": "authorization_code",
             "code": codigo, "redirect_uri": retorno}
    if provedor == "google":
        dados["code_verifier"] = verificador
    token = _json(url, dados=dados)
    acesso = token.get("access_token")
    if not isinstance(acesso, str) or not acesso or any(char.isspace() for char in acesso):
        raise ValueError("Token inválido")
    if provedor == "orcid":
        sujeito = token.get("orcid")
        try:
            sujeito = normalizar_orcid(sujeito) if isinstance(sujeito, str) else ""
        except ValidationError as erro:
            raise ValueError("ORCID inválido") from erro
        if not sujeito:
            raise ValueError("ORCID inválido")
        return {"sujeito": sujeito, "nome": str(token.get("name") or "")[:150], "email": ""}

    usuario = _json("https://openidconnect.googleapis.com/v1/userinfo", headers={"Authorization": f"Bearer {acesso}"})
    sujeito = usuario.get("sub")
    if not isinstance(sujeito, str) or not 0 < len(sujeito) <= 255:
        raise ValueError("Identificador inválido")
    email = str(usuario.get("email") or "").casefold()
    dominio = email.rpartition("@")[2]
    if usuario.get("email_verified") is not True or not dominio or (
        dominio != "gmail.com" and dominio != str(usuario.get("hd") or "").casefold()
    ) or len(email) > 254:
        email = ""
    if email:
        try:
            validate_email(email)
        except ValidationError:
            email = ""
    return {"sujeito": sujeito, "nome": str(usuario.get("name") or "")[:150], "email": email}
