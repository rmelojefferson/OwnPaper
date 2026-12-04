import json
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from django.conf import settings

from .limites import consumir
from .rede import ip_da_requisicao


def verificar(form, request, acao):
    if not settings.OWNPAPER_TURNSTILE_SECRET_KEY:
        return True
    token = request.POST.get("cf-turnstile-response", "").strip()
    if not token or len(token) > 2048:
        form.add_error(None, "Conclua a verificação de segurança antes de enviar.")
        return False
    ip = ip_da_requisicao(request)
    if not consumir("turnstile", ip, ip, limite_ip=30, limite_email=30):
        form.add_error(None, "Aguarde alguns minutos antes de tentar de novo.")
        return False
    consulta = Request(
        "https://challenges.cloudflare.com/turnstile/v0/siteverify",
        data=urlencode({"secret": settings.OWNPAPER_TURNSTILE_SECRET_KEY, "response": token}).encode(),
        headers={"Accept": "application/json"},
    )
    try:
        with urlopen(consulta, timeout=4) as resposta:
            validacao = json.loads(resposta.read(8192))
    except (OSError, ValueError):
        form.add_error(None, "A verificação de segurança está indisponível. Tente de novo em instantes.")
        return False
    if (
        isinstance(validacao, dict) and validacao.get("success") is True and validacao.get("action") == acao
        and validacao.get("hostname") == urlsplit(settings.PUBLIC_BASE_URL).hostname
    ):
        return True
    form.add_error(None, "A verificação de segurança expirou ou foi recusada. Tente de novo.")
    return False
