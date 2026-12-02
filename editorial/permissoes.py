from django.db.models import Q

from .models import PerfilPainel, Publicacao

GRUPO_AUTOR = "Autores / Escritores"
GRUPO_REVISOR = "Revisores"
GRUPO_OPERADOR = "Operadores / Atendimento"


def usuario_painel(user):
    return user.is_authenticated and user.is_active and user.is_staff


def tem_papel(user, nome):
    return usuario_painel(user) and (user.is_superuser or user.groups.filter(name=nome).exists())


def publicacoes_visiveis(user):
    queryset = Publicacao.objects.select_related("versao_atual", "versao_publica")
    if not usuario_painel(user):
        return queryset.none()
    if user.is_superuser:
        return queryset
    escopo = Q(versao_atual__coautorias__autor__usuario=user)
    if tem_papel(user, GRUPO_AUTOR):
        escopo |= Q(responsavel=user)
    if tem_papel(user, GRUPO_REVISOR):
        escopo |= Q(versao_atual__revisoes__revisor=user)
    return queryset.filter(escopo).distinct()


def pode_editar(user, publicacao):
    return usuario_painel(user) and (
        user.is_superuser
        or (
            publicacao.responsavel_id == user.pk
            and tem_papel(user, GRUPO_AUTOR)
            and publicacao.estado not in (Publicacao.Estado.EM_REVISAO, Publicacao.Estado.AGENDADA)
        )
    )


def pode_publicar(user, publicacao):
    return pode_editar(user, publicacao) and (
        user.is_superuser
        or PerfilPainel.objects.filter(usuario=user, pode_publicar_direto=True).exists()
    )
