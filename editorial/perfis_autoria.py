from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from . import turnstile
from .auditoria import registrar
from .autoria import ESTADOS_DA_FICHA
from .leitores import exigencia, leitor_atual
from .limites import consumir
from .midias import _storage, receber
from .models import ArquivoMidia, Autor, Coautoria, Submissao
from .rede import ip_da_requisicao


_VALIDAR_LINK = URLValidator(schemes=["http", "https"])


class FichaAutoriaForm(forms.ModelForm):
    mini_bio = forms.CharField(label="Biografia", required=False, max_length=4000, widget=forms.Textarea(attrs={"rows": 5}))
    instagram = forms.URLField(label="URL do Instagram", required=False, max_length=255, validators=[_VALIDAR_LINK])
    mastodon = forms.URLField(label="URL do Mastodon", required=False, max_length=200, validators=[_VALIDAR_LINK])
    lattes_url = forms.URLField(label="URL do Currículo Lattes", required=False, max_length=200, validators=[_VALIDAR_LINK])
    foto = forms.FileField(
        label="Foto de perfil", required=False, widget=forms.ClearableFileInput(attrs={"accept": ".jpg,.jpeg,.png,.webp"}),
        help_text="Envie um JPG, PNG ou WebP de até 5 MB. Prefira uma imagem quadrada.",
    )
    remover_foto = forms.BooleanField(label="Remover a foto atual", required=False)

    class Meta:
        model = Autor
        fields = ["nome_exibicao", "identificacao_publica", "mini_bio", "instagram", "mastodon", "lattes_url"]
        labels = {"nome_exibicao": "Nome de exibição", "identificacao_publica": "Como deseja assinar suas matérias?"}
        help_texts = {"nome_exibicao": "Em branco, usa o nome completo da sua conta de leitor."}

    def clean_identificacao_publica(self):
        escolha = self.cleaned_data["identificacao_publica"]
        if escolha != Autor.Identificacao.NOME and not self.instance.leitor.nome_usuario:
            raise ValidationError("Defina um nome de usuário em Meu perfil de leitor antes de escolher esta assinatura.")
        return escolha

    def clean_foto(self):
        arquivo = self.cleaned_data["foto"]
        if arquivo and arquivo.size > 5 * 1024 * 1024:
            raise ValidationError("A foto deve ter até 5 MB.")
        return arquivo

    def clean(self):
        dados = super().clean()
        if dados.get("foto") and dados.get("remover_foto"):
            self.add_error("remover_foto", "Escolha entre remover a foto ou enviar uma nova.")
        return dados


@transaction.atomic
def _salvar(form, leitor, foto):
    autor = get_object_or_404(Autor.objects.select_for_update(), leitor=leitor, ficha_liberada=True)
    campos = list(form.Meta.fields)
    for campo in campos:
        setattr(autor, campo, form.cleaned_data[campo])
    autor.nome_completo = leitor.nome
    autor.ficha_publicada_em = autor.ficha_publicada_em or timezone.now()
    if foto or form.cleaned_data["remover_foto"]:
        if foto:
            foto.situacao = ArquivoMidia.Situacao.APROVADA
            foto.decidida_em = timezone.now()
            foto.save(update_fields=["situacao", "decidida_em"])
        autor.foto = foto
        campos.append("foto")
    autor.save(update_fields=[*campos, "nome_completo", "ficha_publicada_em"])
    registrar("ficha_autoria_atualizada", alvo=autor)


@never_cache
@require_http_methods(["GET", "POST"])
def editar(request, token):
    leitor = leitor_atual(request)
    if leitor is None:
        return exigencia(request)
    propostas = Submissao.objects.filter(
        Q(leitor=leitor) | Q(coautorias__leitor=leitor, coautorias__estado=Coautoria.Estado.CONFIRMADA),
        estado__in=ESTADOS_DA_FICHA,
    ).distinct()
    get_object_or_404(propostas, token=token)
    autor = get_object_or_404(Autor.objects.select_related("leitor"), leitor=leitor, ficha_liberada=True)
    form = FichaAutoriaForm(
        request.POST if request.method == "POST" else None, request.FILES if request.method == "POST" else None, instance=autor,
    )
    if request.method == "POST" and form.is_valid() and turnstile.verificar(form, request, "ficha_autoria"):
        if not consumir("ficha_autoria", ip_da_requisicao(request), leitor.email, limite_ip=8, limite_email=5):
            form.add_error(None, "Aguarde alguns minutos para atualizar a ficha novamente.")
        else:
            foto = None
            try:
                if arquivo := form.cleaned_data["foto"]:
                    foto = receber(None, arquivo, f"Foto de {leitor.nome}", ArquivoMidia.Tipo.IMAGEM)
            except ValidationError as erro:
                form.add_error("foto", erro)
            else:
                try:
                    _salvar(form, leitor, foto)
                except BaseException:
                    if foto is not None:
                        foto.delete()
                        _storage().delete(foto.nome_arquivo)
                    raise
                messages.success(request, "Ficha de autor salva.")
                return redirect("editorial:ficha_autor_leitor", token=token)
    return render(request, "editorial/ficha_autor_leitor.html", {"form": form, "autor": autor})
