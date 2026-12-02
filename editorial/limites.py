from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .models import AcessoLeitor, ContadorFormulario

JANELA_SEGUNDOS = 600


@transaction.atomic
def consumir(escopo, ip, email, *, limite_ip=5, limite_email=3):
    periodo = int(timezone.now().timestamp()) // JANELA_SEGUNDOS
    chaves = [
        (
            salted_hmac(f"ownpaper.{escopo}.{tipo}", valor, algorithm="sha256").hexdigest(),
            limite,
        )
        for tipo, valor, limite in (("ip", ip, limite_ip), ("email", email.casefold(), limite_email))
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


def limpar_expirados():
    periodo = int(timezone.now().timestamp()) // JANELA_SEGUNDOS
    ContadorFormulario.objects.filter(periodo__lt=periodo - 2).delete()
    AcessoLeitor.objects.filter(expira_em__lt=timezone.now() - timedelta(days=1)).delete()
