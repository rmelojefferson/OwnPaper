from datetime import timedelta

from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .models import AcessoLeitor, ContadorFormulario
from .rede import ip_da_requisicao

JANELA_SEGUNDOS = 600


@transaction.atomic
def consumir(escopo, ip, email=None, *, limite_ip=5, limite_email=3):
    periodo = int(timezone.now().timestamp()) // JANELA_SEGUNDOS
    limites = [("ip", ip, limite_ip)]
    if email is not None:
        limites.append(("email", email.casefold(), limite_email))
    chaves = [
        (
            salted_hmac(f"ownpaper.{escopo}.{tipo}", valor, algorithm="sha256").hexdigest(),
            limite,
        )
        for tipo, valor, limite in limites
    ]
    contadores = []
    for chave, limite in sorted(chaves):
        contador, _ = ContadorFormulario.objects.select_for_update().get_or_create(chave=chave, periodo=periodo)
        if contador.tentativas >= limite:
            return False
        contadores.append(contador)
    for contador in contadores:
        contador.tentativas += 1
        contador.save(update_fields=["tentativas"])
    return True


def limitar_exportacao_publica(request, escopo, limite):
    if consumir(escopo, ip_da_requisicao(request), limite_ip=limite):
        return None
    return HttpResponse(
        "Aguarde alguns minutos antes de baixar outro arquivo.",
        status=429, content_type="text/plain; charset=utf-8", headers={"Retry-After": str(JANELA_SEGUNDOS)},
    )


def limpar_expirados():
    periodo = int(timezone.now().timestamp()) // JANELA_SEGUNDOS
    ContadorFormulario.objects.filter(periodo__lt=periodo - 2).delete()
    AcessoLeitor.objects.filter(expira_em__lt=timezone.now() - timedelta(days=1)).delete()
