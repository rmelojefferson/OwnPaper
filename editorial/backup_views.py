import shutil

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_safe

from .auditoria import registrar
from .contas import painel_required
from .models import ArquivoMidia, Backup, EmailFila, Submissao
from .paginacao import pagina_de


class BackupForm(forms.Form):
    inclui_midia = forms.BooleanField(label="Incluir arquivos de mídia", initial=True, required=False)


def _admin(user):
    if not user.is_superuser:
        raise PermissionDenied


@transaction.atomic
def _solicitar(user, inclui_midia):
    item = Backup.objects.create(solicitante=user, inclui_midia=inclui_midia)
    registrar("backup_solicitado", usuario=user, alvo=item)
    return item


@painel_required
@require_http_methods(["GET", "POST"])
def lista(request):
    _admin(request.user)
    form = BackupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        _solicitar(request.user, form.cleaned_data["inclui_midia"])
        messages.success(request, "Backup solicitado.")
        return redirect("editorial:backups")
    return render(request, "editorial/backups.html", {
        "form": form,
        "pagina": pagina_de(request, Backup.objects.all()),
    })


@painel_required
@require_safe
def baixar(request, pk):
    _admin(request.user)
    item = get_object_or_404(Backup, pk=pk, situacao=Backup.Situacao.CONCLUIDO, tamanho__gt=0)
    caminho = settings.OWNPAPER_NATIVE_BACKUP_ROOT / item.nome_arquivo
    try:
        arquivo = caminho.open("rb")
    except FileNotFoundError:
        raise Http404 from None
    try:
        registrar("backup_baixado", usuario=request.user, alvo=item, request=request)
    except BaseException:
        arquivo.close()
        raise
    return FileResponse(arquivo, as_attachment=True, filename=item.nome_arquivo, content_type="application/zip")


@painel_required
@require_safe
def saude(request):
    _admin(request.user)
    ultima = Backup.objects.filter(situacao=Backup.Situacao.CONCLUIDO, tamanho__gt=0).order_by("-concluido_em").first()
    return render(request, "editorial/saude.html", {
        "espaco_livre": shutil.disk_usage(settings.BASE_DIR).free,
        "ultimo_backup": ultima,
        "backups_pendentes": Backup.objects.filter(situacao=Backup.Situacao.PENDENTE).count(),
        "emails_pendentes": EmailFila.objects.filter(estado=EmailFila.Estado.PENDENTE).count(),
        "emails_com_falha": EmailFila.objects.filter(estado=EmailFila.Estado.FALHOU).count(),
        "midias_pendentes": ArquivoMidia.objects.filter(situacao=ArquivoMidia.Situacao.PENDENTE, confidencial=False).count(),
        "submissoes_pendentes": Submissao.objects.filter(estado__in=[Submissao.Estado.RECEBIDA, Submissao.Estado.TRIAGEM]).count(),
        "clamav_ativo": settings.OWNPAPER_CLAMAV_ENABLED,
        "smtp_configurado": bool(settings.EMAIL_HOST_USER),
    })
