from django.db.models import Q

from .models import Coautoria, PerfilPainel, Publicacao

GRUPO_AUTOR = "Autores / Escritores"
GRUPO_REVISOR = "Revisores"
GRUPO_EDITOR_EXTERNO = "Editores de propostas externas"
GRUPO_OPERADOR = "Operadores / Atendimento"


def usuario_painel(user):
    return user.is_authenticated and user.is_active and user.is_staff


def tem_papel(user, nome):
    return usuario_painel(user) and (user.is_superuser or user.groups.filter(name=nome).exists())


def pode_tratar_submissoes(user):
    return tem_papel(user, GRUPO_REVISOR) or tem_papel(user, GRUPO_EDITOR_EXTERNO)


def contas_da_autoria(publicacao):
    assinaturas = publicacao.versao_atual.coautorias.exclude(estado=Coautoria.Estado.REJEITADA)
    contas = {pk for par in assinaturas.values_list("autor__usuario_id", "autor__leitor__usuario_id") for pk in par if pk}
    if publicacao.responsavel_id:
        contas.add(publicacao.responsavel_id)
    return contas


def publicacoes_visiveis(user):
    queryset = Publicacao.objects.select_related("versao_atual", "versao_publica")
    if not usuario_painel(user):
        return queryset.none()
    if user.is_superuser:
        return queryset
    escopo = Q(versao_atual__coautorias__autor__usuario=user) | Q(versao_atual__coautorias__autor__leitor__usuario=user)
    if tem_papel(user, GRUPO_AUTOR):
        escopo |= Q(responsavel=user)
    if tem_papel(user, GRUPO_REVISOR):
        escopo |= Q(versao_atual__revisoes__revisor=user)
    if pode_tratar_submissoes(user):
        escopo |= Q(responsavel=user, submissao__isnull=False)
    return queryset.filter(escopo).distinct()


def pode_editar(user, publicacao):
    return usuario_painel(user) and (
        user.is_superuser
        or (
            publicacao.responsavel_id == user.pk
            and publicacao.estado not in (Publicacao.Estado.EM_REVISAO, Publicacao.Estado.AGENDADA)
            and (tem_papel(user, GRUPO_AUTOR) or (pode_tratar_submissoes(user) and hasattr(publicacao, "submissao")))
        )
    )


def pode_publicar(user, publicacao):
    return pode_editar(user, publicacao) and (
        user.is_superuser
        or PerfilPainel.objects.filter(usuario=user, pode_publicar_direto=True).exists()
    )
