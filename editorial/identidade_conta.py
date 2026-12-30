from uuid import uuid4

from django.contrib.auth import get_user_model

from .models import Autor, Leitor


def conta_por_email(email, *, bloquear=False):
    contas = get_user_model().objects
    if bloquear:
        contas = contas.select_for_update()
    return contas.filter(email__iexact=email).first()


def criar_conta_leitor(leitor, *, nome_usuario=""):
    return get_user_model().objects.create_user(
        username=nome_usuario or leitor.nome_usuario or f"leitor{uuid4().hex}",
        email=leitor.email.casefold(), first_name=leitor.nome, is_active=leitor.ativo,
    )


def sincronizar_leitor(usuario):
    perfil = Leitor.objects.filter(usuario=usuario).first()
    if not perfil:
        return
    Leitor.objects.filter(pk=perfil.pk).update(
        nome_usuario=usuario.username, nome=usuario.get_full_name()[:150] or perfil.nome,
        email=usuario.email.casefold(),
    )
    Autor.objects.filter(leitor=perfil).update(nome_completo=usuario.get_full_name() or perfil.nome)
    if usuario.is_staff:
        autor = Autor.objects.filter(leitor=perfil).first()
        if autor and not Autor.objects.filter(usuario=usuario).exists():
            Autor.objects.filter(pk=autor.pk, usuario__isnull=True).update(usuario=usuario)
        elif not autor:
            Autor.objects.filter(usuario=usuario, leitor__isnull=True).update(leitor=perfil)


def sessao_painel_do_leitor(request, leitor):
    return bool(leitor.usuario_id and request.user.pk == leitor.usuario_id and request.user.is_verified())
