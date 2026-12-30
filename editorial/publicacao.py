from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .auditoria import registrar
from .autoria import submissao_com_orcid
from .models import Coautoria, ComentarioRevisao, EventoEditorial, Publicacao, Revisao
from .permissoes import GRUPO_AUTOR, GRUPO_REVISOR, contas_da_autoria, pode_editar, pode_publicar, tem_papel, usuario_painel

Estado = Publicacao.Estado
Decisao = Revisao.Decisao


def _bloquear(pk, versao_id):
    publicacao = Publicacao.objects.select_for_update().get(pk=pk)
    if publicacao.versao_atual_id != versao_id:
        raise ValidationError("O conteúdo mudou. Reabra a publicação antes de continuar.")
    return publicacao


def _registrar(publicacao, usuario, acao):
    EventoEditorial.objects.create(
        publicacao=publicacao,
        versao_id=publicacao.versao_atual_id,
        usuario=usuario,
        acao=acao,
    )
    registrar(acao, usuario=usuario, alvo=publicacao, detalhes=f'Versão {publicacao.versao_atual_id}')


def _trocar_estado(publicacao, estado, usuario, acao):
    publicacao.estado = estado
    publicacao.save()
    _registrar(publicacao, usuario, acao)


@transaction.atomic
def salvar_versao(usuario, form, *, publicacao_id=None, complementos=None, idiomas=None):
    if publicacao_id is None:
        if not tem_papel(usuario, GRUPO_AUTOR):
            raise PermissionDenied
        publicacao = Publicacao.objects.create(slug=form.cleaned_data["slug"], responsavel=usuario)
    else:
        publicacao = _bloquear(publicacao_id, form.cleaned_data["versao"])
        if not pode_editar(usuario, publicacao):
            raise PermissionDenied

    versao = form.save(commit=False)
    versao.publicacao = publicacao
    versao.criada_por = usuario
    versao.complementos = complementos or []
    versao.idiomas = idiomas or []
    versao.save()
    form.save_m2m()
    _atribuir_autoria(versao, publicacao.versao_atual_id, usuario, form.cleaned_data["coautores"])
    publicacao.versao_atual = versao
    publicacao.programada_para = None
    _trocar_estado(publicacao, Estado.RASCUNHO, usuario, "salvou_rascunho")
    return publicacao


def _atribuir_autoria(versao, versao_anterior, usuario, coautores):
    anteriores = {
        item.autor_id: item
        for item in Coautoria.objects.filter(versao_id=versao_anterior, estado=Coautoria.Estado.CONFIRMADA)
    }
    autores = [versao.autor] if versao.autor_id else []
    if (proposta := getattr(versao.publicacao, "submissao", None)) and proposta.vinculo_autoria_obrigatorio:
        coautores = sorted(coautores, key=lambda autor: anteriores[autor.pk].ordem if autor.pk in anteriores else len(anteriores))
    autores.extend(coautores)
    registros = []
    for ordem, autor in enumerate(autores):
        anterior = anteriores.get(autor.pk)
        principal = autor.pk == versao.autor_id
        aceite_explicito = bool(anterior and anterior.aceite_explicito)
        confirmada_por = None
        confirmada_em = None
        if anterior and (principal or aceite_explicito):
            confirmada_por = anterior.decidida_por
            confirmada_em = anterior.decidida_em
        elif principal and (
            autor.usuario_id == usuario.pk
            or (autor.leitor_id and autor.leitor.usuario_id == usuario.pk)
            or (autor.usuario_id is None and autor.leitor_id is None and usuario.is_superuser)
        ):
            confirmada_por = usuario
            confirmada_em = timezone.now()
        registros.append(Coautoria(
            versao=versao, autor=autor, ordem=ordem,
            estado=Coautoria.Estado.CONFIRMADA if confirmada_em else Coautoria.Estado.PENDENTE,
            aceite_explicito=aceite_explicito, atribuida_por=usuario, decidida_por=confirmada_por, decidida_em=confirmada_em,
        ))
    Coautoria.objects.bulk_create(registros)


@transaction.atomic
def responder_autoria(usuario, publicacao_id, versao_id, decisao):
    if not usuario_painel(usuario):
        raise PermissionDenied
    publicacao = _bloquear(publicacao_id, versao_id)
    convites = autorias_da_conta(usuario.pk).filter(versao_id=versao_id)
    item = convites.filter(estado=Coautoria.Estado.PENDENTE).first() or convites.first()
    if item is None:
        raise PermissionDenied
    _registrar_resposta_autoria(item, publicacao, usuario, decisao)


def autorias_da_conta(usuario_id):
    if not usuario_id:
        return Coautoria.objects.none()
    return Coautoria.objects.filter(Q(autor__usuario_id=usuario_id) | Q(autor__leitor__usuario_id=usuario_id))


@transaction.atomic
def responder_autoria_leitor(leitor, convite, decisao):
    if not leitor.usuario_id:
        raise PermissionDenied
    item = autorias_da_conta(leitor.usuario_id).filter(pk=convite).select_related("versao").first()
    if item is None:
        raise PermissionDenied
    publicacao = _bloquear(item.versao.publicacao_id, item.versao_id)
    item.refresh_from_db(fields=["estado"])
    _registrar_resposta_autoria(item, publicacao, leitor.usuario, decisao)


def _registrar_resposta_autoria(item, publicacao, usuario, decisao):
    if publicacao.versao_publica_id == item.versao_id:
        raise ValidationError("Esta versão já está no ar. A atribuição pode ser respondida em um novo rascunho.")
    if item.estado != Coautoria.Estado.PENDENTE:
        raise ValidationError("A atribuição já recebeu uma decisão.")
    if decisao not in {Coautoria.Estado.CONFIRMADA, Coautoria.Estado.REJEITADA}:
        raise ValidationError("Escolha uma decisão.")
    item.estado = decisao
    item.decidida_em = timezone.now()
    item.decidida_por = usuario
    item.aceite_explicito = decisao == Coautoria.Estado.CONFIRMADA
    item.save(update_fields=["estado", "decidida_em", "decidida_por", "aceite_explicito"])
    _registrar(publicacao, usuario, f"autoria_{decisao}")


@transaction.atomic
def enviar_revisao(usuario, publicacao_id, versao_id):
    publicacao = _bloquear(publicacao_id, versao_id)
    if not pode_editar(usuario, publicacao):
        raise PermissionDenied
    if publicacao.estado != Estado.RASCUNHO:
        raise ValidationError("Salve um rascunho antes de solicitar revisão.")
    _trocar_estado(publicacao, Estado.EM_REVISAO, usuario, "solicitou_revisao")


@transaction.atomic
def atribuir_revisores(admin, publicacao_id, versao_id, revisores, *, aleatorios=None):
    if not usuario_painel(admin) or not admin.is_superuser:
        raise PermissionDenied
    publicacao = _bloquear(publicacao_id, versao_id)
    if publicacao.estado != Estado.EM_REVISAO:
        raise ValidationError("A publicação precisa estar em revisão.")
    autoria = contas_da_autoria(publicacao)
    if aleatorios is not None:
        excluidos = autoria.union(Revisao.objects.filter(versao_id=versao_id).values_list("revisor_id", flat=True))
        elegiveis = get_user_model().objects.filter(
            Q(is_superuser=True) | Q(groups__name=GRUPO_REVISOR), is_active=True, is_staff=True,
        ).exclude(pk__in=excluidos)
        ids = elegiveis.order_by().values("pk").distinct()
        revisores = list(get_user_model().objects.filter(pk__in=ids).order_by("?")[:aleatorios])
        if len(revisores) != aleatorios:
            raise ValidationError("Não há revisores elegíveis suficientes para esta quantidade.")
    for revisor in revisores:
        if revisor.pk in autoria or not tem_papel(revisor, GRUPO_REVISOR):
            raise ValidationError("Selecione revisores aptos e desvinculados da autoria da matéria.")
        _, nova = Revisao.objects.get_or_create(
            versao_id=versao_id, revisor=revisor, defaults={"atribuido_por": admin},
        )
        if nova:
            _registrar(publicacao, admin, "atribuiu_revisor")


@transaction.atomic
def concluir_revisao(usuario, publicacao_id, versao_id, decisao, observacoes):
    if not tem_papel(usuario, GRUPO_REVISOR):
        raise PermissionDenied

    publicacao = _bloquear(publicacao_id, versao_id)
    if usuario.pk in contas_da_autoria(publicacao):
        raise PermissionDenied
    revisoes = Revisao.objects.filter(versao_id=versao_id)
    revisao = revisoes.filter(revisor=usuario).first()
    if revisao is None:
        raise PermissionDenied
    if publicacao.estado != Estado.EM_REVISAO or revisao.decisao != Decisao.PENDENTE:
        raise ValidationError("A revisão foi encerrada.")
    if decisao not in (Decisao.APROVAR, Decisao.AJUSTES, Decisao.REJEITAR):
        raise ValidationError("Informe uma decisão.")
    if decisao != Decisao.APROVAR and not observacoes.strip():
        raise ValidationError("Registre o motivo da decisão.")

    revisao.decisao = decisao
    revisao.observacoes = observacoes
    revisao.concluida_em = timezone.now()
    revisao.save(update_fields=["decisao", "observacoes", "concluida_em"])
    _registrar(publicacao, usuario, f"revisao_{decisao}")
    estado = Estado.EM_REVISAO
    if decisao == Decisao.AJUSTES:
        estado = Estado.AJUSTES
    elif decisao == Decisao.REJEITAR:
        estado = Estado.REJEITADA
    elif not revisoes.exclude(decisao=Decisao.APROVAR).exists():
        estado = Estado.APROVADA
    if estado != Estado.EM_REVISAO:
        publicacao.estado = estado
        publicacao.save(update_fields=["estado", "atualizada_em"])


def _publicar(publicacao, usuario, quando):
    ultima_publicacao = publicacao.atualizada_publicamente_em or publicacao.publicada_em
    outra_versao = publicacao.versao_publica_id != publicacao.versao_atual_id
    if ultima_publicacao and outra_versao and (
        publicacao.versao_publica_id or publicacao.versao_atual.criada_em > ultima_publicacao
    ):
        publicacao.atualizada_publicamente_em = quando
    publicacao.versao_publica_id = publicacao.versao_atual_id
    publicacao.publicada_em = publicacao.publicada_em or quando
    publicacao.programada_para = None
    _trocar_estado(publicacao, Estado.PUBLICADA, usuario, "publicou")


@transaction.atomic
def publicar(usuario, publicacao_id, versao_id, quando=None):
    publicacao = _bloquear(publicacao_id, versao_id)
    if not pode_publicar(usuario, publicacao):
        raise PermissionDenied
    if publicacao.estado not in {Estado.APROVADA, Estado.RASCUNHO, Estado.AGENDADA}:
        raise ValidationError("A publicação precisa estar aprovada ou ser elegível a publicação direta.")
    if not publicacao.versao_atual.corpo.strip():
        raise ValidationError("Preencha o texto da matéria antes de publicar ou agendar.")
    if faltam_aceites(publicacao.versao_atual):
        raise ValidationError("Confirme todas as atribuições de autoria antes de publicar.")
    proposta = submissao_com_orcid(publicacao)
    if proposta and (not proposta.orcid or not any(
        autor.leitor_id == proposta.leitor_id for autor in publicacao.versao_atual.assinaturas
    )):
        raise ValidationError("Inclua na autoria a pessoa que enviou a proposta com ORCID obrigatório.")
    proposta = getattr(publicacao, "submissao", None)
    if proposta and proposta.vinculo_autoria_obrigatorio:
        coautores = proposta.coautorias.filter(estado=Coautoria.Estado.CONFIRMADA, leitor__isnull=False)
        if proposta.orcid_coautores_obrigatorio and coautores.filter(orcid="").exists():
            raise ValidationError("Confirme o ORCID da conta de cada coautor antes de publicar.")
        autorizados = set(coautores.values_list("leitor_id", flat=True))
        autorizados.add(proposta.leitor_id)
        autorizados.discard(None)
        assinaturas = {autor.leitor_id for autor in publicacao.versao_atual.assinaturas if autor.leitor_id}
        if assinaturas != autorizados:
            raise ValidationError("Use as contas de leitor vinculadas à proposta na assinatura da matéria.")
    agora = timezone.now()
    data_editorial = publicacao.versao_atual.data_editorial
    if not publicacao.publicada_em and data_editorial and data_editorial > timezone.localdate(quando or agora):
        raise ValidationError("Agende a publicação para a data informada no rascunho ou para um dia posterior.")
    if quando is not None:
        if quando <= agora:
            raise ValidationError("Informe uma data futura.")
        publicacao.programada_para = quando
        _trocar_estado(publicacao, Estado.AGENDADA, usuario, "agendou")
    else:
        _publicar(publicacao, usuario, agora)


def faltam_aceites(versao):
    return versao.coautorias.filter(
        ~Q(estado=Coautoria.Estado.CONFIRMADA) | (~Q(autor_id=versao.autor_id) & Q(aceite_explicito=False)),
    ).exists()


def publicar_agendadas():
    agora = timezone.now()
    elegiveis = Publicacao.objects.filter(estado=Estado.AGENDADA, programada_para__lte=agora)
    total = 0
    for pk in elegiveis.values_list("pk", flat=True).iterator():
        with transaction.atomic():
            publicacao = elegiveis.select_for_update().filter(pk=pk).first()
            if publicacao is None:
                continue
            if faltam_aceites(publicacao.versao_atual):
                publicacao.programada_para = None
                _trocar_estado(publicacao, Estado.RASCUNHO, None, "agendamento_pausado_por_coautoria")
                continue
            _publicar(publicacao, None, agora)
            total += 1
    return total


@transaction.atomic
def despublicar(usuario, publicacao_id, versao_id):
    publicacao = _bloquear(publicacao_id, versao_id)
    if not usuario_painel(usuario) or not usuario.is_superuser:
        raise PermissionDenied
    if publicacao.versao_publica_id is None:
        raise ValidationError("A publicação não está no ar.")
    publicacao.versao_publica = None
    publicacao.programada_para = None
    _trocar_estado(publicacao, Estado.RASCUNHO, usuario, "despublicou")


@transaction.atomic
def comentar_revisao(usuario, publicacao_id, versao_id, dados):
    publicacao = _bloquear(publicacao_id, versao_id)
    atribuida = Revisao.objects.filter(versao_id=versao_id, revisor=usuario).exists()
    if not tem_papel(usuario, GRUPO_REVISOR) or not (usuario.is_superuser or atribuida):
        raise PermissionDenied
    if publicacao.estado != Estado.EM_REVISAO:
        raise ValidationError("A revisão já foi encerrada.")
    ComentarioRevisao.objects.create(
        versao_id=versao_id, revisor=usuario,
        **{campo: dados[campo] for campo in ("trecho", "contexto", "sugestao", "comentario")},
    )
    _registrar(publicacao, usuario, "comentario_de_revisao")


@transaction.atomic
def resolver_comentario(usuario, publicacao_id, versao_id, comentario_id):
    publicacao = _bloquear(publicacao_id, versao_id)
    if not usuario_painel(usuario) or not (usuario.is_superuser or publicacao.responsavel_id == usuario.pk):
        raise PermissionDenied
    item = ComentarioRevisao.objects.select_for_update().filter(
        pk=comentario_id, versao__publicacao=publicacao, resolvido_em__isnull=True,
    ).first()
    if not item:
        raise ValidationError("Este comentário já foi resolvido.")
    item.resolvido_por = usuario
    item.resolvido_em = timezone.now()
    item.save(update_fields=["resolvido_por", "resolvido_em"])
    _registrar(publicacao, usuario, "resolveu_comentario")
