from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import render
from django.views.decorators.http import require_safe

from .auditoria import verificar
from .contas import painel_required
from .models import AuditLog
from .paginacao import pagina_de


@painel_required
@require_safe
def lista(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    termo = request.GET.get("q", "").strip()[:120]
    logs = AuditLog.objects.all()
    if termo:
        logs = logs.filter(
            Q(acao__icontains=termo) | Q(usuario_username__icontains=termo) | Q(alvo_repr__icontains=termo),
        )
    return render(request, "editorial/auditoria.html", {
        "pagina": pagina_de(request, logs),
        "termo": termo,
        "integridade": verificar() if request.GET.get("verificar") == "1" else None,
    })
