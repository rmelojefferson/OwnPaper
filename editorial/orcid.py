import re

from django.core.exceptions import ValidationError


def orcid_sem_formatacao(texto):
    return re.sub(r"^https?://orcid\.org/", "", texto.strip(), flags=re.I).replace("-", "").upper()


def normalizar_orcid(texto):
    if not texto.strip():
        return ""
    bruto = orcid_sem_formatacao(texto)
    if not re.fullmatch(r"[0-9]{15}[0-9X]", bruto):
        raise ValidationError("Informe um ORCID válido.")
    acumulado = 0
    for digito in bruto[:15]:
        acumulado = (acumulado + int(digito)) * 2
    esperado = (12 - acumulado % 11) % 11
    if bruto[-1] != ("X" if esperado == 10 else str(esperado)):
        raise ValidationError("Informe um ORCID válido.")
    return "-".join(bruto[i:i + 4] for i in range(0, 16, 4))
