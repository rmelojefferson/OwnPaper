from ipaddress import ip_address

from django.conf import settings


def _endereco(valor):
    try:
        return ip_address(valor.strip())
    except ValueError:
        return None


def _confiavel(ip):
    return ip is not None and any(ip in rede for rede in settings.OWNPAPER_NATIVE_PROXIES)


def ip_da_requisicao(request):
    remoto = _endereco(request.META.get("REMOTE_ADDR", ""))
    if not _confiavel(remoto):
        return str(remoto) if remoto else ""
    corrente = remoto
    for entrada in reversed(request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")):
        ip = _endereco(entrada)
        if ip is None:
            break
        corrente = ip
        if not _confiavel(ip):
            break
    return str(corrente)
