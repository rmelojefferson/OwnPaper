from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_safe

from .auditoria import registrar
from .contas import emitir_primeiro_acesso, painel_required, pode_emitir_primeiro_acesso, validar_username
from .identidade_conta import sincronizar_leitor
from .models import PerfilPainel
from .permissoes import GRUPO_AUTOR, GRUPO_EDITOR_EXTERNO, GRUPO_OPERADOR, GRUPO_REVISOR
from .paginacao import pagina_de

User = get_user_model()
PAPEIS = [
    (GRUPO_AUTOR, "Autor"),
    (GRUPO_REVISOR, "Revisor"),
    (GRUPO_EDITOR_EXTERNO, "Editor de propostas externas"),
    (GRUPO_OPERADOR, "Operador de atendimento"),
]


class UsuarioForm(forms.Form):
    nome = forms.CharField(label="Nome completo", max_length=150)
    username = forms.CharField(label="Nome de usuário", max_length=150)
    email = forms.EmailField(label="E-mail")
    papeis = forms.MultipleChoiceField(
        label="Papéis no painel", choices=PAPEIS, widget=forms.CheckboxSelectMultiple, required=False,
    )
    pode_publicar_direto = forms.BooleanField(
        label="Pode publicar diretamente", required=False,
        help_text="Deixe desmarcado para que um autor encaminhe os rascunhos para revisão e publicação pela equipe.",
    )
    ativo = forms.BooleanField(label="Conta ativa", required=False)

    def __init__(self, *args, usuario=None, **kwargs):
        self.usuario = usuario or User(is_staff=True, is_active=False)
        super().__init__(*args, **kwargs)
        if self.usuario.pk is None:
            self.fields.pop("ativo")
        else:
            perfil = getattr(self.usuario, "painel_perfil", None)
            self.initial.update(
                nome=self.usuario.get_full_name(),
                username=self.usuario.username,
                email=self.usuario.email,
                papeis=list(self.usuario.groups.values_list("name", flat=True)),
                pode_publicar_direto=bool(perfil and perfil.pode_publicar_direto),
                ativo=self.usuario.is_active,
            )
            if self.usuario.is_staff and not self.usuario.has_usable_password() and not getattr(self.usuario, "perfil_leitor", None):
                self.fields["ativo"].disabled = True
                self.fields["ativo"].help_text = "O titular ativa a conta ao criar a senha pelo link de primeiro acesso."

    def clean_username(self):
        return validar_username(self.cleaned_data["username"], self.usuario)

    def clean_email(self):
        email = self.cleaned_data["email"].casefold()
        if User.objects.filter(email__iexact=email).exclude(pk=self.usuario.pk).exists():
            raise ValidationError("Este e-mail já possui uma conta. Encontre-a em Usuários para ajustar os papéis.")
        return email

    def clean(self):
        dados = super().clean()
        if dados.get("pode_publicar_direto") and GRUPO_AUTOR not in dados.get("papeis", []):
            self.add_error("pode_publicar_direto", "A publicação direta requer o papel de autor.")
        return dados


def _checar_admin(user):
    if not user.is_superuser:
        raise PermissionDenied


@painel_required
@require_safe
def lista(request):
    _checar_admin(request.user)
    termo = request.GET.get("q", "").strip()[:150]
    usuarios = User.objects.prefetch_related("groups").order_by("username", "pk")
    if termo:
        usuarios = usuarios.filter(
            Q(username__icontains=termo) | Q(first_name__icontains=termo) | Q(email__icontains=termo),
        )
    return render(request, "editorial/usuarios.html", {"pagina": pagina_de(request, usuarios), "termo": termo})


@transaction.atomic
def _salvar(dados, *, usuario_id, request):
    if usuario_id is None:
        user = User(is_active=not dados["papeis"])
        user.set_unusable_password()
    else:
        user = get_object_or_404(User.objects.select_for_update(), pk=usuario_id)
        if user.is_superuser:
            raise PermissionDenied
        if not user.is_staff or user.has_usable_password() or getattr(user, "perfil_leitor", None):
            user.is_active = dados["ativo"]
    user.username = validar_username(dados["username"], user)
    user.first_name = dados["nome"]
    user.last_name = ""
    user.email = dados["email"]
    user.is_staff = bool(dados["papeis"])
    user.save()
    sincronizar_leitor(user)
    conhecidos = User.groups.through.objects.filter(user=user, group__name__in=[nome for nome, _ in PAPEIS])
    conhecidos.exclude(group__name__in=dados["papeis"]).delete()
    for nome in dados["papeis"]:
        grupo, _ = Group.objects.get_or_create(name=nome)
        user.groups.add(grupo)
    PerfilPainel.objects.update_or_create(
        usuario=user, defaults={"pode_publicar_direto": dados["pode_publicar_direto"]},
    )
    autor = getattr(user, "perfil_autor", None)
    if autor is not None:
        autor.nome_completo = user.get_full_name()
        autor.save(update_fields=["nome_completo"])
    registrar("usuario_criado" if usuario_id is None else "usuario_editado", usuario=request.user, alvo=user, request=request)
    return user


@painel_required
@require_http_methods(["GET", "POST"])
def editar(request, pk=None):
    _checar_admin(request.user)
    user = None if pk is None else get_object_or_404(User, pk=pk)
    if user is not None and user.is_superuser:
        raise PermissionDenied

    form = UsuarioForm(request.POST or None, usuario=user)
    link = None
    pendente = pode_emitir_primeiro_acesso(user)
    if request.method == "POST":
        if request.POST.get("acao") == "emitir":
            if not pendente:
                raise PermissionDenied
            try:
                link = emitir_primeiro_acesso(user.username, responsavel=request.user)
            except (ValidationError, User.DoesNotExist):
                messages.error(request, "A conta mudou. Revise o cadastro e tente novamente.")
            form = UsuarioForm(usuario=user)
        elif request.POST.get("acao") == "revogar":
            if not pendente:
                raise PermissionDenied
            revogar_link(user.pk, request)
            messages.success(request, "Link revogado.")
            return redirect("editorial:usuario_editar", pk=pk)
        elif form.is_valid():
            try:
                salvo = _salvar(form.cleaned_data, usuario_id=pk, request=request)
            except ValidationError as erro:
                form.add_error("username", erro)
            except IntegrityError:
                if User.objects.filter(email__iexact=form.cleaned_data["email"]).exclude(pk=form.usuario.pk).exists():
                    form.add_error("email", "Este e-mail já possui uma conta.")
                else:
                    try:
                        validar_username(form.cleaned_data["username"], form.usuario)
                    except ValidationError as erro:
                        form.add_error("username", erro)
                    else:
                        raise
            else:
                messages.success(request, "Conta salva.")
                return redirect("editorial:usuario_editar", pk=salvo.pk)
    return render(request, "editorial/usuario_editar.html", {
        "form": form, "usuario_editado": user, "pendente": pendente, "link": link,
    })


@transaction.atomic
def revogar_link(pk, request):
    user = get_object_or_404(User.objects.select_for_update(), pk=pk, is_staff=True)
    if not pode_emitir_primeiro_acesso(user) or user.is_superuser:
        raise PermissionDenied
    user.set_unusable_password()
    user.save(update_fields=["password"])
    PerfilPainel.objects.filter(usuario=user).update(primeiro_acesso_pendente=False)
    registrar("primeiro_acesso_revogado", usuario=request.user, alvo=user, request=request)
