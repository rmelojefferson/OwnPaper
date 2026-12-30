from random import sample

from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.db.models.functions import Lower
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone

from .auditoria import registrar
from .documentos_editaveis import ATRIBUTOS_SELETOR_EDITAVEL
from .envios import LIMITE_ANEXOS_REVISAO
from .midias import _storage
from .models import ArquivoSubmissao, Coautoria, EmailFila, ParecerSubmissao, RodadaRevisaoSubmissao, Submissao
from .permissoes import GRUPO_REVISOR, tem_papel


Estado = Submissao.Estado
PARECERES = (Estado.ACEITA, Estado.AJUSTES, Estado.REJEITADA)
TRANSICOES = {
    Estado.RECEBIDA: (Estado.TRIAGEM, *PARECERES),
    Estado.TRIAGEM: PARECERES,
    Estado.AJUSTES: (Estado.ACEITA, Estado.REJEITADA),
    Estado.ACEITA: (Estado.AJUSTES, Estado.REJEITADA),
}
ESTADOS_COM_PARES = (Estado.RECEBIDA, Estado.TRIAGEM, Estado.AJUSTES)


class DecisaoForm(forms.Form):
    versao = forms.CharField(required=False, max_length=40, widget=forms.HiddenInput)
    rodada = forms.IntegerField(required=False, min_value=1, max_value=2147483647, widget=forms.HiddenInput)
    estado = forms.ChoiceField(label="Decisão sobre o texto", choices=())
    observacao = forms.CharField(label="Mensagem", required=False, max_length=4000, widget=forms.Textarea(attrs={"rows": 4}))
    arquivo_revisao = forms.FileField(
        label="Arquivo revisado (opcional)", required=False,
        widget=forms.ClearableFileInput(attrs=ATRIBUTOS_SELETOR_EDITAVEL),
        help_text="Anexe um DOCX ou ODT de até 10 MB com os comentários ou alterações que quiser compartilhar.",
    )

    def __init__(self, *args, estados, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["estado"].choices = [(estado, estado.label) for estado in estados]

    def clean(self):
        dados = super().clean()
        estado = dados.get("estado")
        if estado in (Estado.AJUSTES, Estado.REJEITADA) and not dados.get("observacao"):
            self.add_error("observacao", "Registre o motivo da decisão.")
        if estado not in (Estado.AJUSTES, Estado.REJEITADA) and dados.get("arquivo_revisao"):
            self.add_error("arquivo_revisao", "Anexe o arquivo junto de um pedido de ajustes ou de uma recusa.")
        return dados


def participantes_da_proposta(proposta):
    pessoas = proposta.coautorias.exclude(leitor__isnull=True).exclude(estado=Coautoria.Estado.REJEITADA)
    participantes = list(pessoas.values_list("leitor__usuario_id", "leitor__email"))
    if proposta.leitor_id:
        participantes.append((proposta.leitor.usuario_id, proposta.leitor.email))
    return {pk for pk, _ in participantes if pk}, {email.casefold() for _, email in participantes if email}


def participa_da_proposta(proposta, usuario):
    contas, emails = participantes_da_proposta(proposta)
    return usuario.pk in contas or bool(usuario.email and usuario.email.casefold() in emails)


def revisores_elegiveis(proposta):
    contas, emails = participantes_da_proposta(proposta)
    return get_user_model().objects.filter(
        Q(is_superuser=True) | Q(groups__name=GRUPO_REVISOR), is_active=True, is_staff=True,
    ).exclude(email="").annotate(email_normalizado=Lower("email")).exclude(
        Q(pk__in=contas) | Q(email_normalizado__in=emails),
    ).distinct().order_by("username")


class AtribuirParesForm(forms.Form):
    primeiro = forms.ModelChoiceField(label="Primeiro revisor", queryset=None)
    segundo = forms.ModelChoiceField(label="Segundo revisor", queryset=None)

    def __init__(self, *args, proposta, **kwargs):
        super().__init__(*args, **kwargs)
        elegiveis = revisores_elegiveis(proposta)
        for campo in self.fields.values():
            campo.queryset = elegiveis

    def clean(self):
        dados = super().clean()
        primeiro, segundo = dados.get("primeiro"), dados.get("segundo")
        if primeiro and segundo and (primeiro == segundo or primeiro.email.casefold() == segundo.email.casefold()):
            raise ValidationError("Escolha duas pessoas com contas e e-mails diferentes.")
        return dados


def manuscrito_atual(proposta):
    atual = proposta.arquivos_adicionais.filter(tipo=ArquivoSubmissao.Tipo.AUTOR).values_list("arquivo_id", flat=True).first()
    return atual or proposta.arquivo_id


def manuscrito_cego(proposta, original):
    return proposta.versoes_cegas.filter(original_id=original).select_related("arquivo").first()


def pode_abrir_rodada(proposta, ultima):
    if proposta.estado not in ESTADOS_COM_PARES or not proposta.leitor_id:
        return False
    return ultima is None or (ultima.encerrada_em is not None and ultima.manuscrito_id != manuscrito_atual(proposta))


def _sortear_revisores(proposta):
    por_email = {}
    for revisor in revisores_elegiveis(proposta):
        por_email.setdefault(revisor.email.casefold(), []).append(revisor)
    if len(por_email) < 2:
        return ()
    return tuple(sample(contas, 1)[0] for contas in sample(list(por_email.values()), 2))


def _abrir_rodada(proposta, revisores, *, usuario=None, origem):
    rodada = proposta.rodadas_revisao.create(manuscrito_id=manuscrito_atual(proposta))
    ParecerSubmissao.objects.bulk_create([ParecerSubmissao(rodada=rodada, revisor=revisor) for revisor in revisores])
    proposta.estado = Estado.TRIAGEM
    proposta.save(update_fields=["estado", "atualizada_em"])
    registrar("submissao_pares_atribuidos", usuario=usuario, alvo=proposta, detalhes=origem)


def atribuir_no_recebimento(proposta):
    if proposta.revisao_pares_automatica and pode_abrir_rodada(proposta, proposta.rodadas_revisao.first()):
        if revisores := _sortear_revisores(proposta):
            _abrir_rodada(proposta, revisores, origem="sorteio automático")


@transaction.atomic
def atribuir_pares(pk, usuario, revisores=None):
    if not usuario.is_superuser:
        raise PermissionDenied
    proposta = get_object_or_404(Submissao.objects.select_for_update(), pk=pk)
    if not pode_abrir_rodada(proposta, proposta.rodadas_revisao.first()):
        raise ValidationError("Aguarde a conclusão da rodada ou o recebimento de uma nova versão.")
    if revisores is None:
        revisores = _sortear_revisores(proposta)
        if not revisores:
            raise ValidationError("São necessárias duas contas de revisão ativas com e-mails distintos e sem vínculo com a autoria.")
        origem = "sorteio pelo painel"
    else:
        ids = {item.pk for item in revisores}
        contas = revisores_elegiveis(proposta).filter(pk__in=ids)
        if len(ids) != 2 or len({item.email.casefold() for item in contas}) != 2:
            raise ValidationError("Escolha dois revisores aptos, com e-mails distintos.")
        origem = "atribuição manual"
    _abrir_rodada(proposta, revisores, usuario=usuario, origem=origem)


def _responder(proposta, usuario, estado, observacao, anexos):
    if not proposta.leitor_id and anexos:
        raise ValidationError("A proposta não tem um destinatário para a revisão.")
    proposta.estado = estado
    proposta.observacao = observacao
    proposta.decidida_por = usuario
    proposta.save(update_fields=["estado", "observacao", "decidida_por", "atualizada_em"])
    if proposta.leitor_id and estado in PARECERES:
        corpo = f'Sua proposta "{proposta.titulo}" recebeu uma decisão. {proposta.get_estado_display()}.\n\n{observacao}'
        if estado != Estado.REJEITADA:
            caminho = reverse("editorial:submissao_complementar", args=[proposta.token])
            corpo += f"\n\nAbra o link para acompanhar e complementar a proposta.\n{settings.PUBLIC_BASE_URL}{caminho}"
        if sum(arquivo.tamanho for arquivo in anexos) > LIMITE_ANEXOS_REVISAO:
            caminhos = [reverse("editorial:submissao_arquivo_autor", args=[proposta.token, arquivo.pk]) for arquivo in anexos]
            corpo += "\n\nEntre na sua conta para baixar os documentos da revisão:\n" + "\n".join(
                settings.PUBLIC_BASE_URL + caminho for caminho in caminhos
            )
        elif anexos:
            corpo += "\n\nOs documentos da revisão seguem em anexo." if len(anexos) > 1 else "\n\nO documento da revisão segue em anexo."
        envio = EmailFila.objects.create(destinatario=proposta.leitor.email, assunto="Atualização da sua proposta", texto=corpo)
        ArquivoSubmissao.objects.bulk_create([
            ArquivoSubmissao(submissao=proposta, arquivo=arquivo, tipo=ArquivoSubmissao.Tipo.REVISAO, envio=envio)
            for arquivo in anexos
        ])
    registrar(f"submissao_{estado}", usuario=usuario, alvo=proposta)


@transaction.atomic
def decidir(pk, usuario, estado, observacao, midia, *, versao=""):
    proposta = get_object_or_404(Submissao.objects.select_for_update(), pk=pk)
    if participa_da_proposta(proposta, usuario):
        raise PermissionDenied
    if proposta.revisao_pares_automatica or proposta.rodadas_revisao.exists():
        raise PermissionDenied
    if proposta.revisao_cega and not usuario.is_superuser and not manuscrito_cego(proposta, manuscrito_atual(proposta)):
        raise PermissionDenied
    if (versao and versao != proposta.atualizada_em.isoformat()) or estado not in TRANSICOES.get(proposta.estado, ()):
        raise ValidationError("A proposta mudou. Reabra a tela antes de responder.")
    _responder(proposta, usuario, estado, observacao, (midia,) if midia else ())


def _encerrar(rodada):
    rodada.encerrada_em = timezone.now()
    rodada.save(update_fields=["encerrada_em"])


def _rodada_ativa(proposta, rodada_id):
    rodada = proposta.rodadas_revisao.filter(pk=rodada_id, encerrada_em__isnull=True).first()
    if rodada is None or rodada.manuscrito_id != manuscrito_atual(proposta):
        raise ValidationError("A rodada mudou. Reabra a proposta antes de registrar a decisão.")
    return rodada


@transaction.atomic
def registrar_parecer(pk, usuario, estado, observacao, midia, *, rodada_id):
    if not tem_papel(usuario, GRUPO_REVISOR):
        raise PermissionDenied
    proposta = get_object_or_404(Submissao.objects.select_for_update(), pk=pk)
    if participa_da_proposta(proposta, usuario):
        raise PermissionDenied
    rodada = _rodada_ativa(proposta, rodada_id)
    if proposta.revisao_cega and not usuario.is_superuser and not manuscrito_cego(proposta, rodada.manuscrito_id):
        raise PermissionDenied
    pareceres = list(rodada.pareceres.select_related("arquivo", "revisor"))
    meu = next((item for item in pareceres if item.revisor_id == usuario.pk), None)
    if meu is None:
        raise PermissionDenied
    outro = next(item for item in pareceres if item.revisor_id != usuario.pk)
    anterior = meu.arquivo
    notificar = estado == Estado.AJUSTES and (meu.estado != estado or meu.observacao != observacao or midia)
    meu.estado, meu.observacao, meu.decidida_em = estado, observacao, timezone.now()
    meu.arquivo = None if estado == Estado.ACEITA else midia or anterior
    meu.save(update_fields=["estado", "observacao", "arquivo", "decidida_em"])
    if anterior and anterior != meu.arquivo:
        nome = anterior.nome_arquivo
        anterior.delete()
        transaction.on_commit(lambda: _storage().delete(nome))
    if notificar:
        caminho = reverse("editorial:submissao_detalhe", args=[pk])
        EmailFila.objects.create(
            destinatario=outro.revisor.email, assunto="Pedido de ajustes para avaliação do par",
            texto=f"Seu par solicitou ajustes em uma proposta. Consulte o parecer e registre sua posição no painel.\n\n{settings.PUBLIC_BASE_URL}{caminho}#pareceres",
        )
    registrar("submissao_parecer_registrado", usuario=usuario, alvo=proposta, detalhes=estado)
    if outro.estado != estado:
        return False
    textos = [item.observacao for item in pareceres if item.observacao]
    anexos = tuple(item.arquivo for item in pareceres if item.arquivo_id)
    _responder(proposta, usuario, estado, "\n\n".join(textos), anexos)
    _encerrar(rodada)
    return True


def pareceres_divergentes(pareceres):
    estados = {item.estado for item in pareceres if item.estado}
    return len(estados) == 2


@transaction.atomic
def concluir_divergencia(pk, usuario, estado, observacao, midia, *, rodada_id):
    if not usuario.is_superuser or estado not in (Estado.AJUSTES, Estado.REJEITADA):
        raise PermissionDenied
    proposta = get_object_or_404(Submissao.objects.select_for_update(), pk=pk)
    if participa_da_proposta(proposta, usuario):
        raise PermissionDenied
    rodada = _rodada_ativa(proposta, rodada_id)
    if not pareceres_divergentes(rodada.pareceres.all()):
        raise ValidationError("Aguarde dois pareceres divergentes antes de responder pela administração.")
    _responder(proposta, usuario, estado, observacao, (midia,) if midia else ())
    _encerrar(rodada)
