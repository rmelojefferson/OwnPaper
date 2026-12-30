import re
import secrets
from datetime import timedelta
from urllib.parse import urlencode, urlsplit

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F
from django.http import Http404, JsonResponse
from django.middleware.csrf import rotate_token
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import oauth_leitor, publicacao as fluxo_publicacao, turnstile
from .autoria import ESTADOS_DO_CONVITE, token_ficha_autoria
from .envios import enfileirar_codigo_leitor
from .identidade_conta import conta_por_email, criar_conta_leitor, sessao_painel_do_leitor, sincronizar_leitor
from .limites import consumir
from .models import AcessoLeitor, Coautoria, IdentidadeLeitor, Leitor, Publicacao, Submissao
from .auditoria import registrar
from .paginacao import pagina_de
from .rede import ip_da_requisicao
from .siteconfig import nome_site

SESSAO_LEITOR = "ownpaper_leitor"
SESSAO_CODIGO = "ownpaper_leitor_codigo"
SESSAO_OAUTH = "ownpaper_leitor_oauth"
SESSAO_OAUTH_RESULTADO = "ownpaper_leitor_oauth_resultado"
SESSAO_VINCULO = "ownpaper_leitor_vinculo"
SESSAO_CADASTRO = "ownpaper_leitor_cadastro"
SESSAO_EMAIL = "ownpaper_leitor_troca_email"
VIGENCIA_SESSAO = timedelta(days=30)


class SolicitarAcessoForm(forms.Form):
    email = forms.EmailField(label="E-mail", max_length=254)
    consentimento = forms.BooleanField(label="Autorizo o uso do e-mail para confirmar meu acesso.")


class CadastroLeitorForm(forms.Form):
    nome = forms.CharField(label="Nome completo", max_length=150, widget=forms.TextInput(attrs={"autocomplete": "name"}))
    nome_usuario = forms.CharField(
        label="Nome de usuário", max_length=150,
        help_text="Aparece nos comentários. Use letras de a a z e números de 0 a 9. Maiúsculas viram minúsculas ao salvar.",
        widget=forms.TextInput(attrs={"autocomplete": "username", "autocapitalize": "none", "spellcheck": "false"}),
    )
    exibir_orcid = forms.BooleanField(
        label="Exibir meu ORCID no perfil público e nas publicações", required=False,
        help_text="Esta preferência vale para o perfil público e matérias em que o ORCID é opcional.",
    )
    orcid_busca_coautoria = forms.BooleanField(
        label="Permitir que leitores me encontrem pelo meu ORCID ao indicar coautores", required=False,
        help_text="A busca aceita o ORCID completo ou parte dele e retorna seu nome de usuário.",
    )
    erro_nome_usuario = "Esse nome de usuário já está em uso. Escolha outro."

    def __init__(self, *args, leitor_id=None, usuario_id=None, identidade_editavel=True,
                 permitir_orcid=False, permitir_busca_orcid=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.leitor_id = leitor_id
        self.usuario_id = usuario_id
        if not identidade_editavel:
            for nome in ("nome", "nome_usuario"):
                self.fields[nome].disabled = True
                self.fields[nome].help_text = "Altere este dado após autenticar-se no painel com dois fatores."
        if not permitir_orcid:
            self.fields.pop("exibir_orcid")
        if not permitir_busca_orcid:
            self.fields.pop("orcid_busca_coautoria")

    def clean_nome(self):
        nome = " ".join(self.cleaned_data["nome"].split())
        if "<" in nome or ">" in nome:
            raise forms.ValidationError("Informe o nome sem os caracteres < ou >.")
        return nome

    def nome_usuario_ocupado(self, nome_usuario):
        return (
            get_user_model().objects.filter(username__iexact=nome_usuario).exclude(pk=self.usuario_id).exists()
            or Leitor.objects.filter(nome_usuario__iexact=nome_usuario).exclude(pk=self.leitor_id).exists()
        )

    def clean_nome_usuario(self):
        nome_usuario = self.cleaned_data["nome_usuario"]
        if self.leitor_id and nome_usuario == self.initial.get("nome_usuario"):
            return nome_usuario
        if not re.fullmatch(r"[A-Za-z0-9]+", nome_usuario):
            raise forms.ValidationError("Use apenas letras de a a z e números de 0 a 9.", code="invalid")
        if len(nome_usuario) > 80:
            raise forms.ValidationError("Use até 80 caracteres no nome de usuário.")
        nome_usuario = nome_usuario.lower()
        if self.nome_usuario_ocupado(nome_usuario):
            raise forms.ValidationError(self.erro_nome_usuario)
        return nome_usuario


class CodigoForm(forms.Form):
    codigo = forms.RegexField(
        label="Código de 6 dígitos", regex=r"^[0-9]{6}$", max_length=6,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "one-time-code"}),
    )


class RespostaCoautoriaForm(forms.Form):
    convite = forms.IntegerField(min_value=1, max_value=2147483647)
    decisao = forms.ChoiceField(choices=[(estado, estado.label) for estado in (Coautoria.Estado.CONFIRMADA, Coautoria.Estado.REJEITADA)])
    origem = forms.ChoiceField(choices=[("publicacao", "Matéria")], required=False)


def _destino(request):
    url = request.POST.get("next") or request.GET.get("next") or reverse("editorial:home")
    if not url.startswith("/") or not url_has_allowed_host_and_scheme(
        url, allowed_hosts={request.get_host()}, require_https=request.is_secure(),
    ):
        return reverse("editorial:home")
    return url


def exigencia(request, *, destino=None):
    query = urlencode({"next": destino or request.path})
    return redirect(f"{reverse('editorial:entrar_leitor')}?{query}")


def leitor_atual(request):
    if not hasattr(request, "_leitor_atual"):
        dados = request.session.get(SESSAO_LEITOR, {})
        request._leitor_atual = None
        if dados.get("fim", 0) >= int(timezone.now().timestamp()):
            request._leitor_atual = Leitor.objects.select_related("usuario").filter(
                pk=dados.get("pk"), ativo=True,
            ).exclude(usuario__is_active=False).first()
    return request._leitor_atual


def _hash(codigo_pk, codigo):
    return salted_hmac("ownpaper.leitores.codigo", f"{codigo_pk}:{codigo}", algorithm="sha256").hexdigest()


@transaction.atomic
def _criar_codigo(request, email):
    email = email.casefold()
    if not consumir("acesso-publico", ip_da_requisicao(request), email):
        return None
    agora = timezone.now()
    codigo = f"{secrets.randbelow(1_000_000):06d}"
    acesso = AcessoLeitor(email=email, expira_em=agora + timedelta(minutes=15))
    acesso.codigo_hash = _hash(acesso.pk, codigo)
    acesso.save()
    enfileirar_codigo_leitor(email, codigo, site=nome_site(), expira_em=acesso.expira_em)
    return acesso


@transaction.atomic
def _validar_codigo(pk, codigo):
    agora = timezone.now()
    acesso = AcessoLeitor.objects.select_for_update().filter(
        pk=pk, expira_em__gt=agora, tentativas__lt=5, usado_em__isnull=True,
    ).first()
    if not acesso:
        return None
    acesso.tentativas += 1
    if not constant_time_compare(_hash(acesso.pk, codigo), acesso.codigo_hash):
        acesso.save(update_fields=["tentativas"])
        return None
    acesso.usado_em = agora
    acesso.save(update_fields=["usado_em", "tentativas"])
    return acesso


@transaction.atomic
def _leitor_por_email_verificado(email):
    usuario = conta_por_email(email, bloquear=True)
    leitor = Leitor.objects.filter(email__iexact=email).first()
    if leitor is None and usuario and usuario.is_active:
        leitor = Leitor.objects.create(
            email=usuario.email.casefold(), nome=usuario.get_full_name()[:150] or usuario.username,
            nome_usuario=usuario.username, usuario=usuario, email_verificado_em=timezone.now(),
        )
        sincronizar_leitor(usuario)
    return leitor


@transaction.atomic
def _identificar(email, *, leitor_id=None, perfil=None, vinculo=None, vinculo_orcid_perfil=False):
    usuario = conta_por_email(email, bloquear=True)
    leitores = Leitor.objects.select_for_update().filter(email__iexact=email)
    if leitor_id is None and perfil is not None:
        leitor, _ = leitores.get_or_create(defaults={
            **perfil, "email": email, "email_verificado_em": timezone.now(),
        })
    else:
        leitor = leitores.filter(pk=leitor_id).first()
    if leitor is None or not leitor.ativo or (usuario and not usuario.is_active):
        return None
    if leitor.usuario_id and (usuario is None or leitor.usuario_id != usuario.pk):
        return None
    if vinculo_orcid_perfil and leitor.orcid and leitor.orcid != vinculo["sujeito"]:
        return None
    if vinculo:
        identidade, _ = IdentidadeLeitor.objects.get_or_create(
            provedor=vinculo["provedor"], sujeito=vinculo["sujeito"], defaults={"leitor": leitor},
        )
        if identidade.leitor_id != leitor.pk:
            transaction.set_rollback(True)
            return None
    alteracoes = dict(perfil) if perfil is not None and not leitor.nome_usuario else {}
    if usuario is None:
        usuario = criar_conta_leitor(leitor, nome_usuario=alteracoes.get("nome_usuario", ""))
    elif alteracoes and not usuario.is_staff:
        usuario.username = alteracoes["nome_usuario"]
        usuario.first_name = alteracoes["nome"]
        usuario.save(update_fields=["username", "first_name"])
    if not leitor.usuario_id:
        alteracoes["usuario"] = usuario
    if usuario.is_staff and leitor.nome_usuario != usuario.username:
        alteracoes["nome_usuario"] = usuario.username
    if vinculo and vinculo["provedor"] == "orcid" and not leitor.orcid:
        alteracoes["orcid"] = vinculo["sujeito"]
    if alteracoes:
        for campo, valor in alteracoes.items():
            setattr(leitor, campo, valor)
        leitor.save(update_fields=alteracoes.keys())
    return leitor


def _logar(request, leitor, destino):
    request.session.cycle_key()
    for chave in (SESSAO_CODIGO, SESSAO_OAUTH, SESSAO_OAUTH_RESULTADO, SESSAO_VINCULO, SESSAO_CADASTRO, SESSAO_EMAIL):
        request.session.pop(chave, None)
    request.session[SESSAO_LEITOR] = {
        "pk": leitor.pk, "fim": int((timezone.now() + VIGENCIA_SESSAO).timestamp()),
    }
    rotate_token(request)
    messages.success(request, "Acesso confirmado.")
    return redirect(destino)


_ROTAS_ACESSO = {
    "entrada": "entrar_leitor", "codigo": "codigo_leitor", "cadastro": "cadastro_leitor", "perfil": "perfil_leitor",
}


def _preparar_cadastro(request, destino, *, email, nome, vinculo, leitor=None):
    request.session.cycle_key()
    request.session.pop(SESSAO_CODIGO, None)
    request.session.pop(SESSAO_VINCULO, None)
    request.session[SESSAO_CADASTRO] = {
        "email": email, "nome": leitor.nome if leitor else nome, "leitor_id": leitor.pk if leitor else None,
        "usuario_id": leitor.usuario_id if leitor else None,
        "vinculo": vinculo, "destino": destino, "fim": int((timezone.now() + timedelta(minutes=15)).timestamp()),
        "mostrar_preferencia_orcid": bool((vinculo or {}).get("provedor") == "orcid" or (leitor and leitor.orcid_autoria)),
        "exibir_orcid": bool(leitor and leitor.exibir_orcid),
    }


def _redirecionar_etapa(request, etapa, destino):
    query = {"next": destino}
    if request.GET.get("modal") == "1":
        query["modal"] = "1"
    caminho = reverse(f"editorial:{_ROTAS_ACESSO[etapa]}")
    return redirect(f"{caminho}?{urlencode(query)}")


def _pagina_acesso(request, form, destino, *, etapa="entrada"):
    modal = request.GET.get("modal") == "1"
    caminho = reverse(f"editorial:{_ROTAS_ACESSO[etapa]}")
    leitor = leitor_atual(request) if etapa == "perfil" else None
    return render(request, "editorial/leitor_form.html" if modal else "editorial/leitor_acesso.html", {
        "form": form, "next": destino, "etapa": etapa,
        "vinculo_provedor": oauth_leitor.provedores_habilitados().get(request.session.get(SESSAO_VINCULO, {}).get("provedor")),
        "acao_leitor": caminho + ("?modal=1" if modal else ""),
        "token_ficha_autoria": token_ficha_autoria(leitor),
        "orcid_vinculado": leitor.orcid if leitor else "",
        "pode_vincular_orcid": bool(leitor and not leitor.orcid and "orcid" in oauth_leitor.provedores_habilitados()),
        "destino_orcid": destino if request.GET.get("next") else reverse("editorial:perfil_leitor"),
        "email_leitor": leitor.email if leitor else "",
    })


@never_cache
@require_http_methods(["GET", "POST"])
def entrar(request):
    destino = _destino(request)
    vinculo = request.session.get(SESSAO_VINCULO, {})
    if vinculo and vinculo["fim"] < int(timezone.now().timestamp()):
        request.session.pop(SESSAO_VINCULO, None)
        vinculo = {}
    if (
        request.method == "GET" and request.GET.get("modal") != "1" and not vinculo
        and urlsplit(destino).path != request.path and leitor_atual(request)
    ):
        return redirect(destino)
    form = SolicitarAcessoForm(request.POST or None)
    if request.method == "POST" and form.is_valid() and turnstile.verificar(form, request, "entrar_leitor"):
        acesso = _criar_codigo(request, form.cleaned_data["email"])
        if acesso is not None:
            request.session.pop(SESSAO_CADASTRO, None)
            request.session[SESSAO_CODIGO] = str(acesso.pk)
            if vinculo:
                request.session[SESSAO_VINCULO] = {**vinculo, "codigo": str(acesso.pk), "fim": int(acesso.expira_em.timestamp())}
            return _redirecionar_etapa(request, "codigo", destino)
        form.add_error(None, "Aguarde alguns minutos para solicitar outro código.")
    return _pagina_acesso(request, form, destino)


@never_cache
@require_http_methods(["GET", "POST"])
def confirmar(request):
    destino = _destino(request)
    pk = request.session.get(SESSAO_CODIGO)
    if not pk:
        return _redirecionar_etapa(request, "entrada", destino)
    form = CodigoForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        vinculo = request.session.get(SESSAO_VINCULO, {})
        if vinculo.get("codigo") != pk or vinculo.get("fim", 0) < int(timezone.now().timestamp()):
            vinculo = None
        acesso = _validar_codigo(pk, form.cleaned_data["codigo"])
        if acesso is None:
            form.add_error("codigo", "Código incorreto, expirado ou já utilizado.")
        else:
            leitor = _leitor_por_email_verificado(acesso.email)
            if leitor is None or (leitor.ativo and not leitor.nome_usuario):
                _preparar_cadastro(
                    request, destino, email=acesso.email, nome=(vinculo or {}).get("nome") or acesso.nome_sugerido,
                    vinculo=vinculo, leitor=leitor,
                )
                return _redirecionar_etapa(request, "cadastro", destino)
            if leitor.ativo:
                leitor = _identificar(acesso.email, leitor_id=leitor.pk, vinculo=vinculo)
                if leitor:
                    return _logar(request, leitor, destino)
            form.add_error(None, "Não foi possível acessar esta conta.")
    return _pagina_acesso(request, form, destino, etapa="codigo")


@never_cache
@require_http_methods(["GET", "POST"])
def cadastrar(request):
    cadastro = request.session.get(SESSAO_CADASTRO, {})
    destino = cadastro.get("destino") or _destino(request)
    if cadastro.get("fim", 0) < int(timezone.now().timestamp()):
        request.session.pop(SESSAO_CADASTRO, None)
        return _redirecionar_etapa(request, "entrada", destino)
    form = CadastroLeitorForm(
        request.POST if request.method == "POST" else None,
        initial={"nome": cadastro.get("nome", ""), "exibir_orcid": cadastro.get("exibir_orcid", False)},
        leitor_id=cadastro.get("leitor_id"), usuario_id=cadastro.get("usuario_id"),
        permitir_orcid=cadastro.get("mostrar_preferencia_orcid", False),
    )
    if request.method == "POST" and form.is_valid():
        try:
            leitor = _identificar(
                cadastro["email"], leitor_id=cadastro.get("leitor_id"), perfil=form.cleaned_data,
                vinculo=cadastro.get("vinculo"),
            )
        except IntegrityError:
            if not form.nome_usuario_ocupado(form.cleaned_data["nome_usuario"]):
                raise
            form.add_error("nome_usuario", form.erro_nome_usuario)
        else:
            if leitor:
                return _logar(request, leitor, destino)
            request.session.pop(SESSAO_CADASTRO, None)
            messages.error(request, "Não foi possível concluir este acesso. Entre novamente.")
            return _redirecionar_etapa(request, "entrada", destino)
    return _pagina_acesso(request, form, destino, etapa="cadastro")


@never_cache
@require_http_methods(["GET", "POST"])
def perfil(request):
    leitor = leitor_atual(request)
    if not leitor:
        return exigencia(request)
    destino = _destino(request)
    identidade_editavel = not (leitor.usuario and leitor.usuario.is_staff) or sessao_painel_do_leitor(request, leitor)
    form = CadastroLeitorForm(
        request.POST if request.method == "POST" else None,
        initial={"nome": leitor.nome, "nome_usuario": leitor.nome_usuario, "exibir_orcid": leitor.exibir_orcid,
                 "orcid_busca_coautoria": leitor.orcid_busca_coautoria},
        leitor_id=leitor.pk, usuario_id=leitor.usuario_id, identidade_editavel=identidade_editavel,
        permitir_orcid=True, permitir_busca_orcid=bool(leitor.orcid_autoria),
    )
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                dados = dict(form.cleaned_data)
                if identidade_editavel and leitor.usuario_id:
                    usuario = get_user_model().objects.select_for_update().get(pk=leitor.usuario_id, is_active=True)
                    usuario.username, usuario.first_name, usuario.last_name = dados["nome_usuario"], dados["nome"], ""
                    usuario.save(update_fields=["username", "first_name", "last_name"])
                elif not identidade_editavel:
                    dados.pop("nome")
                    dados.pop("nome_usuario")
                atualizados = Leitor.objects.filter(pk=leitor.pk, ativo=True).update(**dados)
                if not atualizados:
                    transaction.set_rollback(True)
        except IntegrityError:
            if not form.nome_usuario_ocupado(form.cleaned_data["nome_usuario"]):
                raise
            form.add_error("nome_usuario", form.erro_nome_usuario)
        else:
            if not atualizados:
                return exigencia(request)
            messages.success(request, "Perfil atualizado.")
            return redirect(destino)
    return _pagina_acesso(request, form, destino, etapa="perfil")


class AlterarEmailForm(forms.Form):
    email = forms.EmailField(label="Novo e-mail", max_length=254, widget=forms.EmailInput(attrs={"autocomplete": "email"}))


@never_cache
@require_http_methods(["GET", "POST"])
def alterar_email(request):
    leitor = leitor_atual(request)
    if not leitor:
        return exigencia(request)
    if leitor.usuario and leitor.usuario.is_staff and not sessao_painel_do_leitor(request, leitor):
        return render(request, "editorial/alterar_email_leitor.html", {
            "email_atual": leitor.email, "exige_painel": True,
        }, status=403)
    pendente = request.session.get(SESSAO_EMAIL, {})
    em_confirmacao = (
        pendente.get("leitor") == leitor.pk and pendente.get("anterior") == leitor.email
        and pendente.get("fim", 0) > timezone.now().timestamp() and request.GET.get("confirmar") == "1"
    )
    form = (CodigoForm if em_confirmacao else AlterarEmailForm)(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        if em_confirmacao:
            acesso = _validar_codigo(pendente["codigo"], form.cleaned_data["codigo"])
            if not acesso:
                form.add_error("codigo", "Código incorreto, expirado ou já utilizado.")
            else:
                request.session.pop(SESSAO_EMAIL, None)
                try:
                    with transaction.atomic():
                        if leitor.usuario_id:
                            get_user_model().objects.select_for_update().get(pk=leitor.usuario_id, is_active=True)
                        alterado = Leitor.objects.filter(pk=leitor.pk, email=leitor.email, ativo=True).update(
                            email=acesso.email, email_verificado_em=acesso.usado_em,
                        )
                        if alterado and leitor.usuario_id:
                            get_user_model().objects.filter(pk=leitor.usuario_id).update(email=acesso.email)
                except IntegrityError:
                    alterado = False
                if alterado:
                    request.session.cycle_key()
                    rotate_token(request)
                    registrar("email_leitor_alterado", alvo=leitor)
                    messages.success(request, "E-mail atualizado.")
                    return redirect("editorial:perfil_leitor")
                messages.error(request, "Não foi possível salvar esse endereço. Informe outro e-mail.")
                return redirect("editorial:alterar_email_leitor")
        elif turnstile.verificar(form, request, "alterar_email_leitor"):
            email = form.cleaned_data["email"].casefold()
            if email == leitor.email.casefold():
                form.add_error("email", "Este e-mail já está associado à sua conta.")
            elif not consumir("alterar-email-leitor", ip_da_requisicao(request), str(leitor.pk), limite_ip=8, limite_email=4):
                form.add_error(None, "Aguarde antes de solicitar outro código.")
            elif acesso := _criar_codigo(request, email):
                request.session[SESSAO_EMAIL] = {
                    "leitor": leitor.pk, "anterior": leitor.email, "codigo": str(acesso.pk),
                    "destino": email, "fim": int(acesso.expira_em.timestamp()),
                }
                return redirect(reverse("editorial:alterar_email_leitor") + "?confirmar=1")
            else:
                form.add_error(None, "Aguarde antes de solicitar outro código.")
    return render(request, "editorial/alterar_email_leitor.html", {
        "form": form, "em_confirmacao": em_confirmacao, "email_atual": leitor.email,
        "email_novo": pendente.get("destino") if em_confirmacao else "",
    })


@never_cache
@require_GET
def autorias(request):
    leitor = leitor_atual(request)
    if leitor is None:
        return exigencia(request)
    propostas = Submissao.objects.filter(leitor=leitor)
    publicacoes = Publicacao.objects.filter(
        versao_publica__coautorias__autor__leitor=leitor,
        versao_publica__coautorias__estado=Coautoria.Estado.CONFIRMADA,
    ).select_related("versao_publica").distinct()
    return render(request, "editorial/autorias_leitor.html", {
        "pagina": pagina_de(request, propostas), "publicacoes": publicacoes,
    })


@transaction.atomic
def _responder_coautoria(leitor, chave, decisao):
    convite = get_object_or_404(leitor.convites_autoria, pk=chave)
    proposta = get_object_or_404(Submissao.objects.select_for_update(), pk=convite.submissao_id, estado__in=ESTADOS_DO_CONVITE)
    if decisao == Coautoria.Estado.CONFIRMADA and proposta.orcid_coautores_obrigatorio and (
        not convite.orcid or not Leitor.objects.filter(pk=leitor.pk, ativo=True, orcid=convite.orcid).exists()
    ):
        raise ValidationError("Confirme o vínculo do ORCID da sua conta em Meu perfil de leitor antes de aceitar.")
    alterados = leitor.convites_autoria.filter(pk=chave, estado=Coautoria.Estado.PENDENTE).update(
        estado=decisao, decidida_em=timezone.now(),
    )
    if alterados:
        registrar(f"coautoria_submissao_{decisao}", alvo=proposta)
    return bool(alterados)


@never_cache
@require_http_methods(["GET", "POST"])
def coautorias(request):
    leitor = leitor_atual(request)
    if leitor is None:
        return exigencia(request)
    if request.method == "POST":
        form = RespostaCoautoriaForm(request.POST)
        if not form.is_valid():
            raise Http404
        dados = form.cleaned_data
        try:
            if dados["origem"] == "publicacao":
                fluxo_publicacao.responder_autoria_leitor(leitor, dados["convite"], dados["decisao"])
                messages.success(request, "Resposta à coautoria registrada.")
            elif _responder_coautoria(leitor, dados["convite"], dados["decisao"]):
                messages.success(request, "Resposta à coautoria registrada.")
        except ValidationError as erro:
            messages.error(request, " ".join(erro.messages))
        destino = reverse("editorial:coautorias_leitor")
        return redirect(destino + "?tipo=publicacoes" if dados["origem"] == "publicacao" else destino)
    tipo_publicacoes = request.GET.get("tipo") == "publicacoes"
    if tipo_publicacoes:
        convites = fluxo_publicacao.autorias_da_conta(leitor.usuario_id).filter(
            versao_id=F("versao__publicacao__versao_atual_id"),
        ).exclude(
            estado=Coautoria.Estado.PENDENTE, versao__publicacao__versao_publica__isnull=False,
            versao_id=F("versao__publicacao__versao_publica_id"),
        ).select_related("versao").order_by("-pk")
    else:
        convites = leitor.convites_autoria.select_related("submissao").order_by("-pk")
    return render(request, "editorial/coautorias_leitor.html", {
        "pagina": pagina_de(request, convites), "estados_ativos": ESTADOS_DO_CONVITE, "tipo_publicacoes": tipo_publicacoes,
    })


@require_POST
def sair(request):
    for chave in (SESSAO_LEITOR, SESSAO_CODIGO, SESSAO_OAUTH, SESSAO_OAUTH_RESULTADO, SESSAO_VINCULO, SESSAO_CADASTRO, SESSAO_EMAIL):
        request.session.pop(chave, None)
    request.session.cycle_key()
    rotate_token(request)
    messages.success(request, "Você saiu da sua conta de leitor.")
    return redirect(_destino(request))


def _retorno_oauth(provedor):
    return settings.PUBLIC_BASE_URL + reverse("editorial:oauth_leitor_retorno", args=[provedor])


@never_cache
@require_POST
def oauth_iniciar(request, provedor):
    if provedor not in oauth_leitor.provedores_habilitados():
        raise Http404
    vincular = provedor == "orcid" and request.POST.get("vincular") == "1"
    leitor = leitor_atual(request) if vincular else None
    if vincular and (leitor is None or leitor.orcid):
        raise Http404
    estado, verificador = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    canal = secrets.token_urlsafe(24) if request.POST.get("modal") == "1" else ""
    request.session.pop(SESSAO_VINCULO, None)
    request.session.pop(SESSAO_CODIGO, None)
    request.session.pop(SESSAO_CADASTRO, None)
    request.session.pop(SESSAO_OAUTH_RESULTADO, None)
    request.session[SESSAO_OAUTH] = {
        "provedor": provedor, "estado": estado, "verificador": verificador, "destino": _destino(request),
        "fim": int((timezone.now() + timedelta(minutes=10)).timestamp()),
        "canal": canal,
    }
    if leitor:
        request.session[SESSAO_OAUTH] = {**request.session[SESSAO_OAUTH], "vincular_leitor": leitor.pk}
    url = oauth_leitor.autorizar(provedor, _retorno_oauth(provedor), estado, verificador)
    if canal:
        return JsonResponse({"url": url, "canal": canal})
    return redirect(url)


@never_cache
@require_GET
def oauth_progresso(request):
    canal = request.GET.get("canal", "")
    # Uma consulta com o cookie anterior à rotação não deve apagar o cookie novo.
    sessao = type(request.session)(session_key=request.session.session_key)
    dados = sessao.get(SESSAO_OAUTH_RESULTADO, {})
    if (
        canal and len(canal) <= 64 and dados.get("fim", 0) >= int(timezone.now().timestamp())
        and constant_time_compare(dados.get("canal", ""), canal)
    ):
        return JsonResponse({"resultado": dados["resultado"]})
    return JsonResponse({"resultado": "pendente"})


def _janela_oauth(request, canal="", resultado="erro"):
    if canal:
        request.session[SESSAO_OAUTH_RESULTADO] = {
            "canal": canal, "resultado": resultado,
            "fim": int((timezone.now() + timedelta(minutes=2)).timestamp()),
        }
    resposta = render(request, "editorial/leitor_oauth_janela.html", {"resultado": resultado})
    resposta.headers["Referrer-Policy"] = "no-referrer"
    return resposta


def _terminar_oauth(request, fluxo, *, leitor=None, resultado="erro", erro=""):
    destino = fluxo["destino"]
    if leitor:
        resposta = _logar(request, leitor, destino)
        if fluxo.get("canal"):
            return _janela_oauth(request, fluxo["canal"], "sucesso")
        return resposta
    if fluxo.get("canal"):
        return _janela_oauth(request, fluxo["canal"], resultado)
    if resultado == "cadastro":
        return _redirecionar_etapa(request, "cadastro", destino)
    if erro:
        messages.error(request, erro)
    return exigencia(request, destino=destino)


@never_cache
@require_GET
def oauth_retorno(request, provedor):
    if provedor not in oauth_leitor.provedores_habilitados():
        raise Http404
    fluxo = request.session.get(SESSAO_OAUTH, {})
    estado = request.GET.get("state", "")
    codigo = request.GET.get("code", "")
    corresponde = (
        fluxo.get("provedor") == provedor and len(estado) <= 128
        and constant_time_compare(fluxo["estado"], estado)
    )
    if not corresponde or fluxo.get("fim", 0) < int(timezone.now().timestamp()):
        if fluxo.get("canal"):
            return _janela_oauth(request, fluxo["canal"] if corresponde else "")
        messages.error(request, "Este pedido de acesso expirou. Inicie o acesso de novo.")
        return exigencia(request, destino=reverse("editorial:home"))
    request.session.pop(SESSAO_OAUTH, None)
    try:
        if not 0 < len(codigo) <= 2048:
            raise ValueError("Código inválido")
        perfil = oauth_leitor.perfil(provedor, codigo, _retorno_oauth(provedor), fluxo["verificador"])
    except (OSError, ValueError):
        return _terminar_oauth(request, fluxo, erro="Não foi possível confirmar o acesso pelo provedor. Tente novamente.")
    vinculo = {"provedor": provedor, "sujeito": perfil["sujeito"]}
    if fluxo.get("vincular_leitor"):
        anterior = leitor_atual(request)
        conectado = anterior and anterior.pk == fluxo["vincular_leitor"] and _identificar(
            anterior.email, leitor_id=anterior.pk, vinculo=vinculo, vinculo_orcid_perfil=True,
        )
        if conectado:
            messages.success(request, "ORCID vinculado à sua conta de leitor.")
        else:
            messages.error(request, "Não foi possível vincular este ORCID. Confira se ele já pertence a outra conta de leitor.")
        if fluxo.get("canal"):
            return _janela_oauth(request, fluxo["canal"], "sucesso" if conectado else "erro")
        return redirect(fluxo["destino"] if conectado else "editorial:perfil_leitor")
    identidade = IdentidadeLeitor.objects.filter(**vinculo).select_related("leitor").first()
    email = identidade.leitor.email if identidade else perfil["email"]
    if not email:
        request.session[SESSAO_VINCULO] = {
            **vinculo, "nome": perfil["nome"], "fim": int((timezone.now() + timedelta(minutes=15)).timestamp()),
        }
        return _terminar_oauth(request, fluxo, resultado="vinculo")
    leitor = identidade.leitor if identidade else _leitor_por_email_verificado(email)
    if leitor is None or (leitor.ativo and not leitor.nome_usuario):
        _preparar_cadastro(request, fluxo["destino"], email=email, nome=perfil["nome"], vinculo=vinculo, leitor=leitor)
        return _terminar_oauth(request, fluxo, resultado="cadastro")
    if leitor.ativo:
        leitor = _identificar(email, leitor_id=leitor.pk, vinculo=vinculo)
        if leitor:
            return _terminar_oauth(request, fluxo, leitor=leitor)
    return _terminar_oauth(request, fluxo, erro="Não foi possível acessar esta conta.")
