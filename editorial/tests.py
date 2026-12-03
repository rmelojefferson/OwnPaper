import base64
import json
import re
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.serializers import serialize
from django.core.serializers.json import DjangoJSONEncoder
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django_otp import DEVICE_ID_SESSION_KEY
from django_otp.oath import totp
from django_otp.plugins.otp_static.models import StaticDevice, StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice

from .contas import emitir_primeiro_acesso, primeiro_acesso_token
from .importacao import importar_contas
from .models import Autor, Categoria, PerfilPainel, Publicacao, Revisao, Tag
from .permissoes import GRUPO_AUTOR, GRUPO_REVISOR
from .publicacao import publicar_agendadas

User = get_user_model()
SENHA = "Urbano-3421-afluente!"


def entrar_verificado(client, user):
    device = TOTPDevice.objects.create(user=user, name="default")
    client.force_login(user)
    session = client.session
    session[DEVICE_ID_SESSION_KEY] = device.persistent_id
    session.save()


class AcessoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user("redatora", password=SENHA, is_staff=True)
        cls.user.groups.add(Group.objects.create(name=GRUPO_AUTOR))

    def test_fluxo_real_login_qr_termos(self):
        painel = reverse("editorial:painel")
        login = reverse("two_factor:login")
        setup = reverse("two_factor:setup")
        self.assertRedirects(self.client.get(painel), login + "?next=/admin/", fetch_redirect_response=False)
        res = self.client.post(login, {
            "login_view-current_step": "auth",
            "auth-username": self.user.username,
            "auth-password": SENHA,
        })
        self.assertRedirects(res, painel, fetch_redirect_response=False)
        self.assertRedirects(self.client.get(painel), setup, fetch_redirect_response=False)
        res = self.client.get(setup)
        self.assertContains(res, "Configurar autenticador")
        res = self.client.post(setup, {"setup_view-current_step": "welcome"})
        self.assertContains(res, "Validar e ativar")
        svg = self.client.get(reverse("two_factor:qr"))
        self.assertEqual(svg.headers["Content-Type"].split(";")[0], "image/svg+xml")
        self.assertIn(b"<svg", svg.content)
        chave = self.client.session["django_two_factor-qr_secret_key"]
        codigo = totp(base64.b32decode(chave))
        res = self.client.post(setup, {"setup_view-current_step": "generator", "generator-token": codigo})
        self.assertEqual(res.status_code, 302)
        self.assertTrue(TOTPDevice.objects.filter(user=self.user, confirmed=True).exists())
        termos = reverse("editorial:termos")
        self.assertRedirects(self.client.get(painel), termos + "?next=%2Fadmin%2F", fetch_redirect_response=False)
        res = self.client.post(termos, {"aceitou": "on", "next": "https://exemplo.invalid/"}, follow=True)
        self.assertEqual(res.redirect_chain, [(painel, 303)])
        self.assertContains(res, "Visão geral")
        self.assertTrue(PerfilPainel.objects.get(usuario=self.user).aceitou_termos_atuais())
        self.assertIn("text/html", res.headers["Content-Type"])

    def test_trocar_username_valida_caixa_e_preserva_url_do_autor(self):
        User.objects.create_user("NomeOcupado")
        autor = Autor.objects.create(usuario=self.user, slug="minha-autoria", nome_completo="Nome original")
        entrar_verificado(self.client, self.user)
        conta = reverse("editorial:conta")
        dados = {"nome": "Nome público", "username": "nomeocupado", "identificacao_publica": "ambos"}
        with override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False):
            res = self.client.post(conta, dados)
            self.assertContains(res, "já está em uso")
            dados["username"] = "novo.usuario"
            self.assertRedirects(self.client.post(conta, dados), conta)
        self.user.refresh_from_db()
        self.assertEqual(self.user.username, "novo.usuario")
        self.assertContains(self.client.get(autor.get_absolute_url()), "Nome público (@novo.usuario)")
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create_user("Novo.Usuario")

    def test_primeiro_acesso_tem_prazo_revogacao_e_uso_unico(self):
        user = User.objects.create_user("conta.pendente", is_staff=True, is_active=False)
        user.groups.add(Group.objects.get(name=GRUPO_AUTOR))
        self.assertFalse(primeiro_acesso_token.pendente(user))
        primeiro = urlsplit(emitir_primeiro_acesso(user.username)).path
        novo = urlsplit(emitir_primeiro_acesso(user.username)).path
        self.assertContains(self.client.get(primeiro), "Este link expirou")
        user.refresh_from_db()
        with patch("django.core.signing.time.time", return_value=timezone.now().timestamp() + 259201):
            self.assertFalse(primeiro_acesso_token.check_token(user, novo.rstrip("/").split("/")[-1]))
        form_url = self.client.get(novo).url
        self.assertContains(self.client.get(form_url), "Nome de usuário")
        res = self.client.post(form_url, {
            "nome": "Nome de autora",
            "username": "assinatura",
            "identificacao_publica": "username",
            "new_password1": SENHA,
            "new_password2": SENHA,
        })
        self.assertRedirects(res, reverse("two_factor:login"), fetch_redirect_response=False)
        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertTrue(user.check_password(SENHA))
        self.assertEqual(user.perfil_autor.assinatura_publica, "@assinatura")
        self.assertContains(self.client.get(novo), "Este link expirou")


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False)
class PublicacaoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        grupo_autor = Group.objects.create(name=GRUPO_AUTOR)
        grupo_revisor = Group.objects.create(name=GRUPO_REVISOR)
        cls.admin = User.objects.create_superuser("editora", email="editora@example.test", password=SENHA)
        cls.autor = User.objects.create_user("autor", password=SENHA, is_staff=True)
        cls.autor.groups.add(grupo_autor)
        cls.revisores = [User.objects.create_user(f"revisor{i}", is_staff=True) for i in range(3)]
        for revisor in cls.revisores:
            revisor.groups.add(grupo_revisor)
        cls.perfil = Autor.objects.create(usuario=cls.autor, nome_completo="Autor local", slug="autor")
        cls.categoria = Categoria.objects.create(nome="Estudos", slug="estudos")
        cls.tag = Tag.objects.create(nome="Pesquisa", slug="pesquisa")

    def setUp(self):
        self.autor_client = Client()
        self.admin_client = Client()
        entrar_verificado(self.admin_client, self.admin)
        entrar_verificado(self.autor_client, self.autor)

    def _dados(self, **novos):
        return {
            "titulo": "Texto inicial",
            "corpo": "<p>Trecho público</p><script>Indevido</script><a href='javascript:alert(1)'>link</a>",
            "slug": "texto",
            "autor": self.perfil.pk,
            "categoria": self.categoria.pk,
            "tags": [self.tag.pk],
            **novos,
        }

    def _nova_publicacao(self):
        res = self.autor_client.post(reverse("editorial:criar_publicacao"), self._dados())
        self.assertEqual(res.status_code, 302)
        pub = Publicacao.objects.get()
        url = reverse("editorial:detalhe_painel", args=[pub.pk])
        self.assertEqual(res.url, url)
        return pub, url

    def _acao(self, client, url, pub, acao, **dados):
        return client.post(url, {"acao": acao, "versao": pub.versao_atual_id, **dados})

    def test_revisores_independentes_e_edicoes_privadas(self):
        pub, url = self._nova_publicacao()
        self.assertEqual(self.client.get(pub.get_absolute_url()).status_code, 404)
        self.assertEqual(self._acao(self.autor_client, url, pub, "publicar").status_code, 403)
        self.assertEqual(self._acao(self.autor_client, url, pub, "enviar").status_code, 302)
        self.assertEqual(
            self._acao(self.admin_client, url, pub, "atribuir", revisores=[r.pk for r in self.revisores[:2]]).status_code,
            302,
        )
        clientes = [Client() for _ in self.revisores]
        for client, revisor in zip(clientes, self.revisores):
            entrar_verificado(client, revisor)
        self.assertEqual(self._acao(clientes[2], url, pub, "decidir", decisao="aprovar").status_code, 404)
        self.assertContains(clientes[0].get(url), "Prévia da versão")
        self.assertEqual(self._acao(clientes[0], url, pub, "decidir", decisao="aprovar").status_code, 302)
        pub.refresh_from_db()
        self.assertEqual(pub.estado, Publicacao.Estado.EM_REVISAO)
        self.assertEqual(self._acao(clientes[1], url, pub, "decidir", decisao="aprovar").status_code, 302)
        pub.refresh_from_db()
        self.assertEqual(pub.estado, Publicacao.Estado.APROVADA)
        self.assertEqual(Revisao.objects.filter(decisao="aprovar").count(), 2)
        self.assertEqual(self._acao(self.admin_client, url, pub, "publicar").status_code, 302)
        editar = reverse("editorial:editar_publicacao", args=[pub.pk])
        res = self.autor_client.post(editar, self._dados(titulo="Rascunho reservado", versao=pub.versao_atual_id))
        self.assertEqual(res.status_code, 302)
        res = self.autor_client.post(editar, self._dados(titulo="Versão antiga", versao=pub.versao_atual_id))
        self.assertContains(res, "O conteúdo mudou")
        res = self.client.get(pub.get_absolute_url())
        self.assertContains(res, "Texto inicial")
        self.assertNotContains(res, "Rascunho reservado")
        self.assertNotContains(res, "javascript:")
        self.assertNotContains(res, "Indevido")
        self.assertNotContains(self.client.get("/busca/?q=reservado"), "Rascunho reservado")
        self.assertContains(self.client.get("/tags/"), "Pesquisa")
        self.assertContains(self.client.get("/rss.xml"), "Texto inicial")
        self.assertContains(self.client.get("/sitemap.xml"), pub.get_absolute_url())

    def test_atribuicao_aleatoria_e_comentario_de_revisao_ficam_privados(self):
        from .models import ComentarioRevisao

        pub, url = self._nova_publicacao()
        self.assertEqual(self._acao(self.autor_client, url, pub, "enviar").status_code, 302)
        self.assertEqual(self._acao(self.admin_client, url, pub, "atribuir", aleatorios=1).status_code, 302)
        atribuicao = Revisao.objects.get(versao_id=pub.versao_atual_id)
        self.assertNotEqual(atribuicao.revisor_id, self.autor.pk)
        revisor = Client()
        entrar_verificado(revisor, atribuicao.revisor)
        res = self._acao(
            revisor, url, pub, "comentar_revisao", comentario="Avaliação interna", trecho="Trecho",
        )
        self.assertEqual(res.status_code, 302)
        nota = ComentarioRevisao.objects.get()
        self.assertContains(self.autor_client.get(url), "Avaliação interna")
        self.assertEqual(self.client.get(url).status_code, 302)
        res = self._acao(self.autor_client, url, pub, "resolver_comentario", comentario=nota.pk)
        self.assertEqual(res.status_code, 302)
        nota.refresh_from_db()
        self.assertEqual(nota.resolvido_por, self.autor)

    def test_agendamento_so_publica_no_horario_e_move_uma_vez(self):
        pub, url = self._nova_publicacao()
        futuro = timezone.now() + timedelta(hours=2)
        res = self._acao(self.admin_client, url, pub, "agendar", quando=futuro.isoformat())
        self.assertEqual(res.status_code, 302)
        self.assertEqual(publicar_agendadas(), 0)
        self.assertEqual(self.client.get(pub.get_absolute_url()).status_code, 404)
        with patch("editorial.publicacao.timezone.now", return_value=futuro + timedelta(minutes=1)):
            self.assertEqual(publicar_agendadas(), 1)
            self.assertEqual(publicar_agendadas(), 0)
        self.assertContains(self.client.get(pub.get_absolute_url()), "Trecho público")


class ImportacaoTests(TestCase):
    def test_preserva_identidades_senhas_papeis_e_autenticadores(self):
        ativos = User.objects.create_user("editora.local", password=SENHA, is_staff=True)
        suspenso = User.objects.create_user("autor.local", is_staff=True, is_active=False)
        papel = Group.objects.create(name=GRUPO_AUTOR)
        suspenso.groups.add(papel)
        otp = TOTPDevice.objects.create(user=ativos, name="default", last_t=20, drift=1)
        dispositivo = StaticDevice.objects.create(user=ativos, name="backup-codes")
        codigo = StaticToken.objects.create(device=dispositivo, token="1234567890")
        dados = json.loads(json.dumps({
            "formato": "ownpaper-contas-v1",
            "auth": serialize("python", User.objects.all(), fields=[
                "username", "password", "first_name", "last_name", "email", "is_staff",
                "is_active", "is_superuser", "last_login", "date_joined", "groups",
            ]),
            "papeis": {papel.pk: papel.name},
            "otp": serialize("python", [otp]),
            "dispositivos_recuperacao": serialize("python", [dispositivo]),
            "codigos_recuperacao": serialize("python", [codigo]),
            "perfis": [{"id": 37, "usuario_id": suspenso.pk}],
            "autores": [{
                "id": 76, "usuario_admin_id": suspenso.pk, "nome_completo": "Nome local", "username": "slug-local",
            }],
        }, cls=DjangoJSONEncoder))
        User.objects.all().delete()
        self.assertEqual(importar_contas(dados), 2)
        self.assertTrue(User.objects.get(pk=ativos.pk).check_password(SENHA))
        user = User.objects.get(pk=suspenso.pk)
        self.assertFalse(user.is_active)
        self.assertFalse(primeiro_acesso_token.pendente(user))
        self.assertTrue(user.groups.filter(name=GRUPO_AUTOR).exists())
        self.assertEqual(user.perfil_autor.slug, "slug-local")
        self.assertEqual(TOTPDevice.objects.get(pk=otp.pk).key, otp.key)
        self.assertEqual(TOTPDevice.objects.get(pk=otp.pk).last_t, 20)
        self.assertEqual(StaticToken.objects.get(pk=codigo.pk).token, codigo.token)
        with self.assertRaises(ValidationError):
            importar_contas(dados)


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False)
class IndexadorTests(TestCase):
    def setUp(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.upload_class = SimpleUploadedFile
        self.admin = User.objects.create_superuser("admin.teste", email="admin@example.test", password=SENHA)
        entrar_verificado(self.client, self.admin)

    def _upload(self, texto):
        return self.client.post(reverse("editorial:indexador_painel"), {
            "arquivo_csv": self.upload_class("registros.csv", texto.encode("utf-8"), content_type="text/csv"),
        })

    def test_importa_busca_e_exporta_sem_expor_inativos_ou_formulas(self):
        from .indexador import COLUNAS
        from .models import RegistroIndexador

        cabecalho = ",".join(COLUNAS)
        res = self._upload(
            cabecalho + '\n"=Pesquisa pública",2024,Revista,Resumo,pesquisa,doi:1,'
            'https://example.test/obra,Autoria,,1\nPrivado,2025,Revista,Resumo,,doi:2,,Autoria,,0\n'
        )
        self.assertEqual(res.status_code, 302)
        existente = RegistroIndexador.objects.get(doi="doi:1")
        self.assertContains(self.client.get(existente.get_absolute_url()), "=Pesquisa pública")
        self.assertContains(self.client.get("/indexador/?termo_1=Autoria&termo_2=Pesquisa"), "=Pesquisa pública")
        self.assertEqual(self.client.get(RegistroIndexador.objects.get(doi="doi:2").get_absolute_url()).status_code, 404)
        csv = self.client.get(reverse("editorial:indexador_exportar", args=["indexador"]))
        conteudo = b"".join(csv.streaming_content).decode("utf-8")
        self.assertIn("'=Pesquisa pública", conteudo)
        self.assertNotIn("Privado", conteudo)
        self.assertEqual(self._upload(cabecalho + "\nNovo,2024,,Novo,,DOI:1,,Outro,,1\n").status_code, 302)
        existente.refresh_from_db()
        self.assertEqual(existente.titulo, "Novo")
        self.assertEqual(existente.autores.get().nome, "Outro")

    def test_csv_com_cabecalho_duplicado_e_recusado(self):
        from .indexador import COLUNAS
        from .models import RegistroIndexador

        self.assertContains(self._upload(",".join([*COLUNAS, "doi"])), "O cabeçalho deve conter")
        self.assertFalse(RegistroIndexador.objects.exists())

    def test_csv_com_clamav_ativo_e_indisponivel_e_recusado(self):
        from .indexador import COLUNAS
        from .models import RegistroIndexador

        with override_settings(OWNPAPER_CLAMAV_ENABLED=True):
            with patch("editorial.antivirus.socket.create_connection", side_effect=TimeoutError):
                self.assertContains(self._upload(",".join(COLUNAS) + "\n"), "ClamAV indisponível")
        self.assertFalse(RegistroIndexador.objects.exists())


class AuditoriaTests(TestCase):
    def test_cadeia_detecta_adulteracao_e_truncamento(self):
        from .auditoria import registrar, verificar
        from .models import AuditLog

        primeiro = registrar("primeiro")
        segundo = registrar("segundo")
        self.assertEqual(verificar(), {"ok": True, "sequencia": 2})
        self.assertEqual(segundo.hash_anterior, primeiro.hash_registro)
        segundo.detalhes = "modificado"
        with self.assertRaises(ValidationError):
            segundo.save()
        AuditLog.objects.filter(pk=segundo.pk).update(detalhes="modificado pelo banco")
        self.assertEqual(verificar(), {"ok": False, "sequencia": 2})
        AuditLog.objects.filter(pk=segundo.pk).delete()
        self.assertEqual(verificar(), {"ok": False, "sequencia": 2})


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False)
class UsuariosPainelTests(TestCase):
    def test_admin_cria_inativo_define_papeis_e_revoga_primeiro_acesso(self):
        admin = User.objects.create_superuser("admin.editorial", email="editor@example.test", password=SENHA)
        entrar_verificado(self.client, admin)
        res = self.client.post(reverse("editorial:usuario_novo"), {
            "nome": "Autora do projeto", "username": "autorapendente",
            "email": "autora@example.test", "papeis": [GRUPO_AUTOR, GRUPO_REVISOR],
            "pode_publicar_direto": "on", "ativo": "on",
        })
        user = User.objects.get(username="autorapendente")
        self.assertFalse(user.is_active)
        self.assertFalse(user.has_usable_password())
        self.assertEqual(set(user.groups.values_list("name", flat=True)), {GRUPO_AUTOR, GRUPO_REVISOR})
        self.assertTrue(user.painel_perfil.pode_publicar_direto)
        url = reverse("editorial:usuario_editar", args=[user.pk])
        self.assertRedirects(res, url)
        self.assertFalse(primeiro_acesso_token.pendente(user))
        emitido = self.client.post(url, {"acao": "emitir"})
        self.assertContains(emitido, "Link privado de acesso")
        self.assertIn("no-store", emitido.headers["Cache-Control"])
        user.refresh_from_db()
        self.assertTrue(primeiro_acesso_token.pendente(user))
        self.assertRedirects(self.client.post(url, {"acao": "revogar"}), url)
        self.assertFalse(primeiro_acesso_token.pendente(user))
        self.assertEqual(self.client.get(reverse("editorial:usuario_editar", args=[admin.pk])).status_code, 403)


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False)
class PaginasInstitucionaisTests(TestCase):
    def test_site_so_expoe_a_versao_institucional_publicada(self):
        from .models import PaginaInstitucional

        admin = User.objects.create_superuser("gestora", "gestora@example.test", password=SENHA)
        entrar_verificado(self.client, admin)
        nova = reverse("editorial:pagina_nova")
        dados = {"caminho": "sobre/equipe", "titulo": "Nossa equipe", "corpo": "<p>Apresentação</p>"}
        self.assertEqual(self.client.post(nova, dados).status_code, 302)
        pagina = PaginaInstitucional.objects.get()
        edicao = reverse("editorial:pagina_editar", args=[pagina.pk])
        publica = pagina.get_absolute_url()
        visitante = Client()
        self.assertEqual(visitante.get(publica).status_code, 404)
        self.assertEqual(self.client.post(edicao, {
            **dados, "acao": "publicar", "versao": pagina.versao_atual_id,
        }).status_code, 302)
        pagina.refresh_from_db()
        self.assertContains(visitante.get(publica), "Apresentação")
        self.assertContains(visitante.get("/sitemap.xml"), publica)
        res = self.client.post(edicao, {
            **dados, "titulo": "Revisão privada", "versao": pagina.versao_atual_id,
        })
        self.assertEqual(res.status_code, 302)
        self.assertNotContains(visitante.get(publica), "Revisão privada")
        self.assertContains(
            self.client.post(nova, {**dados, "caminho": "admin/portal"}), "Este endereço é reservado.",
        )


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False)
class TaxonomiasTests(TestCase):
    def test_termo_pendente_precisa_de_outra_pessoa_para_aprovar(self):
        autor = User.objects.create_user("autorrevisor", is_staff=True)
        outro = User.objects.create_user("revisora", is_staff=True)
        escrita = Group.objects.create(name=GRUPO_AUTOR)
        revisao = Group.objects.create(name=GRUPO_REVISOR)
        autor.groups.add(escrita, revisao)
        outro.groups.add(revisao)
        cliente_autor = Client()
        cliente_revisao = Client()
        entrar_verificado(cliente_autor, autor)
        entrar_verificado(cliente_revisao, outro)
        nova = reverse("editorial:taxonomia_nova", args=["categoria"])
        resposta = cliente_autor.post(nova, {"nome": "Pensamento crítico", "descricao": "Uma proposta"})
        self.assertEqual(resposta.status_code, 302)
        categoria = Categoria.objects.get()
        self.assertEqual(categoria.situacao, "pendente")
        decidir = reverse("editorial:taxonomia_decidir", args=["categoria", categoria.pk])
        self.assertEqual(cliente_autor.post(decidir, {"acao": "aprovar"}).status_code, 403)
        form = cliente_autor.get(reverse("editorial:criar_publicacao")).context["form"]
        self.assertNotIn(categoria, form.fields["categoria"].queryset)
        self.assertEqual(cliente_revisao.post(decidir, {"acao": "aprovar"}).status_code, 302)
        form = cliente_autor.get(reverse("editorial:criar_publicacao")).context["form"]
        self.assertIn(categoria, form.fields["categoria"].queryset)


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False)
class CoautoriaTests(TestCase):
    def test_publicacao_depende_de_confirmacao_e_perfil_publico_inclui_coautoria(self):
        editora = User.objects.create_superuser("editora", "editora@example.test", password=SENHA)
        convidada = User.objects.create_user("coautora", is_staff=True)
        coautora = Autor.objects.create(usuario=convidada, nome_completo="Coautora confirmada", slug="coautora")
        cliente_convidada = Client()
        entrar_verificado(cliente_convidada, convidada)
        entrar_verificado(self.client, editora)

        res = self.client.post(reverse("editorial:criar_publicacao"), {
            "titulo": "Artigo assinado", "slug": "artigo-assinado",
            "corpo": "<p>Corpo do artigo</p>", "coautores": [coautora.pk],
        })
        pub = Publicacao.objects.get()
        detalhe = res.url
        dados = {"acao": "publicar", "versao": pub.versao_atual_id}
        res = self.client.post(detalhe, dados)
        self.assertContains(res, "Confirme todas as atribuições de autoria")
        self.assertEqual(self.client.get(pub.get_absolute_url()).status_code, 404)
        self.assertEqual(self.client.post(detalhe, {**dados, "acao": "autoria", "decisao": "confirmada"}).status_code, 403)
        res = cliente_convidada.post(detalhe, {**dados, "acao": "autoria", "decisao": "confirmada"})
        self.assertEqual(res.status_code, 302)
        self.assertEqual(self.client.post(detalhe, dados).status_code, 302)
        self.assertContains(self.client.get(pub.get_absolute_url()), "Coautora confirmada")
        self.assertContains(self.client.get(coautora.get_absolute_url()), "Artigo assinado")
        self.assertContains(self.client.get(reverse("editorial:autores")), "Coautora confirmada")
        self.assertContains(self.client.get("/busca/?autor=Coautora"), "Artigo assinado")
        self.assertContains(self.client.get("/busca/?termo_1=Artigo&termo_2=Coautora"), "Artigo assinado")
        self.assertNotContains(self.client.get("/busca/?termo_1=Artigo&termo_2=Outro"), "Artigo assinado")


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False)
class MidiasTests(TestCase):
    def setUp(self):
        from tempfile import TemporaryDirectory

        pasta = TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.enterContext(override_settings(OWNPAPER_NATIVE_MEDIA_ROOT=pasta.name))
        self.editora = User.objects.create_superuser("gerencia", "gerencia@example.test", password=SENHA)
        entrar_verificado(self.client, self.editora)

    def test_imagem_fica_privada_e_so_sai_quando_aprovada_e_publicada(self):
        from io import BytesIO

        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image
        from PIL.PngImagePlugin import PngInfo

        from .models import ArquivoMidia

        png = BytesIO()
        metadados = PngInfo()
        metadados.add_text("Comentário", "metadado a remover")
        Image.new("RGB", (24, 12), "#394051").save(png, format="PNG", pnginfo=metadados)
        form = {"titulo": "Capa", "tipo": "imagem", "arquivo": SimpleUploadedFile("capa.png", png.getvalue())}
        res = self.client.post(reverse("editorial:midia_enviar"), form)
        self.assertEqual(res.status_code, 302)
        midia = ArquivoMidia.objects.get()
        public_url = reverse("editorial:midia_publica", args=[midia.pk])
        priv_url = reverse("editorial:midia_visualizar", args=[midia.pk])
        visitante = Client()
        self.assertEqual(visitante.get(priv_url).status_code, 302)
        privado = self.client.get(priv_url)
        with Image.open(BytesIO(b"".join(privado.streaming_content))) as limpa:
            self.assertNotIn("Comentário", limpa.info)
            self.assertEqual(limpa.size, (24, 12))
        self.assertEqual(visitante.get(public_url).status_code, 404)

        nova = self.client.post(reverse("editorial:criar_publicacao"), {
            "titulo": "Artigo com capa", "slug": "artigo-com-capa", "corpo": "<p>Texto</p>",
            "imagem_capa": str(midia.pk),
        })
        pub = Publicacao.objects.get()
        self.assertEqual(self.client.post(nova.url, {"acao": "publicar", "versao": pub.versao_atual_id}).status_code, 302)
        self.assertEqual(visitante.get(public_url).status_code, 404)
        aprovacao = reverse("editorial:midia_detalhe", args=[midia.pk])
        self.assertEqual(self.client.post(aprovacao, {"acao": "aprovar"}).status_code, 302)
        self.assertEqual(visitante.get(public_url).headers["Content-Type"], "image/png")
        self.assertContains(visitante.get(pub.get_absolute_url()), public_url)

    def test_pdf_e_regravado_e_arquivo_incompativel_e_recusado(self):
        from io import BytesIO

        from django.core.files.uploadedfile import SimpleUploadedFile
        from pypdf import PdfReader, PdfWriter

        from .models import ArquivoMidia

        pdf = BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(144, 72)
        writer.add_metadata({"/Author": "Remover autor privado"})
        writer.write(pdf)
        post_url = reverse("editorial:midia_enviar")
        dados = {"titulo": "Documento", "tipo": "documento"}
        res = self.client.post(post_url, {**dados, "arquivo": SimpleUploadedFile("dados.pdf", b"arquivo comum")})
        self.assertContains(res, "Selecione um documento PDF válido")
        self.assertFalse(ArquivoMidia.objects.exists())
        res = self.client.post(post_url, {**dados, "arquivo": SimpleUploadedFile("dados.pdf", pdf.getvalue())})
        self.assertEqual(res.status_code, 302)
        midia = ArquivoMidia.objects.get()
        arquivo = self.client.get(reverse("editorial:midia_visualizar", args=[midia.pk]))
        limpo = PdfReader(BytesIO(b"".join(arquivo.streaming_content)))
        self.assertIsNone(limpo.metadata.author)
        self.assertEqual(len(limpo.pages), 1)


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False, EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class ContatosTests(TestCase):
    def test_operador_so_responde_atribuido_e_envio_e_idempotente(self):
        from uuid import uuid4

        from django.core import mail

        from .envios import processar_fila
        from .models import EmailFila, MensagemContato
        from .permissoes import GRUPO_OPERADOR

        publico = Client()
        post = {
            "nome": "Visitante", "email": "visitante@example.test", "assunto": "Teste",
            "mensagem": "Minha mensagem", "consentimento": "on",
        }
        contato = reverse("editorial:contato")
        self.assertEqual(publico.post(contato, post).status_code, 302)
        mensagem = MensagemContato.objects.get()
        operador = User.objects.create_user("operador", is_staff=True, first_name="Pessoa operadora")
        operador.groups.add(Group.objects.create(name=GRUPO_OPERADOR))
        admin = User.objects.create_superuser("gestora-contato", "admin@example.test", password=SENHA)
        painel = reverse("editorial:contato_detalhe", args=[mensagem.pk])
        cliente_operador = Client()
        entrar_verificado(cliente_operador, operador)
        entrar_verificado(self.client, admin)
        self.assertEqual(cliente_operador.get(painel).status_code, 404)
        self.assertEqual(self.client.post(painel, {
            "acao": "atribuicao", "atribuicao-responsavel": operador.pk, "atribuicao-idempotencia": uuid4(),
        }).status_code, 302)
        self.assertContains(cliente_operador.get(painel), "Minha mensagem")
        dados = {
            "acao": "resposta", "resposta-idempotencia": uuid4(),
            "resposta-destinatario": "outro@example.test", "resposta-assunto": "Resposta",
            "resposta-corpo": "<p>Respondemos a solicitação.</p><script>indevido</script>",
        }
        self.assertEqual(cliente_operador.post(painel, dados).status_code, 302)
        self.assertEqual(cliente_operador.post(painel, dados).status_code, 302)
        self.assertEqual(EmailFila.objects.count(), 1)
        self.assertEqual(processar_fila(), 1)
        self.assertEqual(processar_fila(), 0)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [post["email"]])
        self.assertNotIn("indevido", mail.outbox[0].alternatives[0].content)
        mensagem.refresh_from_db()
        self.assertEqual(mensagem.status, "respondida")
        self.assertContains(cliente_operador.get(painel), "Enviado")

    def test_rate_limit_por_email_e_honeypot(self):
        from .models import MensagemContato

        dados = {"nome": "Teste", "email": "contato@example.test", "mensagem": "Olá", "consentimento": "on"}
        url = reverse("editorial:contato")
        self.assertEqual(self.client.post(url, {**dados, "sitio": "preenchido"}).status_code, 302)
        self.assertFalse(MensagemContato.objects.exists())
        for _ in range(3):
            self.assertEqual(self.client.post(url, dados).status_code, 302)
        self.assertEqual(self.client.post(url, dados).status_code, 429)
        self.assertEqual(MensagemContato.objects.count(), 3)


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False, EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class NewsletterTests(TestCase):
    def test_confirmacao_e_cancelamento_por_post_e_envio_respeita_consentimento(self):
        from uuid import uuid4

        from django.core import mail

        from .envios import processar_fila
        from .models import CampanhaNewsletter, EmailFila, InscritoNewsletter

        publico = Client()
        url = reverse("editorial:newsletter")
        self.assertEqual(publico.post(url, {
            "acao": "inscrever", "inscrever-email": "Pessoa@Example.test", "inscrever-consentimento": "on",
        }).status_code, 302)
        inscrito = InscritoNewsletter.objects.get()
        self.assertFalse(inscrito.ativo)
        self.assertEqual(processar_fila(), 1)
        link = urlsplit(mail.outbox[0].body.splitlines()[-1]).path
        self.assertContains(publico.get(link), "Confirmar inscrição")
        inscrito.refresh_from_db()
        self.assertFalse(inscrito.ativo)
        self.assertEqual(publico.post(link).status_code, 302)
        inscrito.refresh_from_db()
        self.assertTrue(inscrito.ativo and inscrito.consentimento)
        self.assertContains(publico.get(link), "já foi usado")

        admin = User.objects.create_superuser("newsletter-admin", "editor@example.test", password=SENHA)
        entrar_verificado(self.client, admin)
        ficha = reverse("editorial:newsletter_campanha_nova")
        campanha = {
            "titulo": "Boletim", "assunto": "Atualização", "corpo": "<p>Nova publicação.</p>",
            "idempotencia": uuid4(),
        }
        res = self.client.post(ficha, campanha)
        self.assertEqual(res.status_code, 302)
        self.assertEqual(self.client.post(ficha, campanha).status_code, 302)
        self.assertEqual(CampanhaNewsletter.objects.count(), 1)
        pendente = EmailFila.objects.get(campanha__isnull=False)
        cancelamento = urlsplit(pendente.texto.splitlines()[-1]).path
        self.assertContains(publico.get(cancelamento), "Cancelar inscrição")
        self.assertEqual(publico.post(cancelamento).status_code, 302)
        self.assertEqual(processar_fila(), 1)
        pendente.refresh_from_db()
        self.assertEqual(pendente.estado, "cancelado")
        self.assertEqual(len(mail.outbox), 1)
        self.assertContains(self.client.get(res.url), "Cancelados")


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False, EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class LeitoresTests(TestCase):
    def test_codigo_de_leitor_modera_comentario_e_avalia_sem_acesso_administrativo(self):
        from django.core import mail

        from .envios import processar_fila
        from .models import Avaliacao, Comentario, Leitor

        editora = User.objects.create_superuser("moderadora", "moderacao@example.test", password=SENHA)
        entrar_verificado(self.client, editora)
        res = self.client.post(reverse("editorial:criar_publicacao"), {
            "titulo": "Artigo para comentários", "slug": "artigo-para-comentarios",
            "corpo": "<p>Texto</p>", "comentarios_habilitados": "on",
        })
        pub = Publicacao.objects.get()
        self.assertEqual(self.client.post(res.url, {"acao": "publicar", "versao": pub.versao_atual_id}).status_code, 302)
        leitor = Client()
        comentario_url = reverse("editorial:comentar", args=[pub.slug])
        self.assertEqual(leitor.post(comentario_url, {"texto": "Sem conta"}).status_code, 302)
        self.assertFalse(Comentario.objects.exists())
        res = leitor.post(reverse("editorial:entrar_leitor"), {
            "email": "pessoa@example.test", "nome": "Leitora de teste",
            "consentimento": "on", "next": pub.get_absolute_url(),
        })
        self.assertEqual(res.status_code, 302)
        self.assertFalse(Leitor.objects.exists())
        self.assertEqual(processar_fila(), 1)
        codigo = re.search(r"\b[0-9]{6}\b", mail.outbox[0].body).group()
        self.assertContains(leitor.post(res.url, {"codigo": "000000" if codigo != "000000" else "000001"}), "Código incorreto")
        self.assertRedirects(leitor.post(res.url, {"codigo": codigo}), pub.get_absolute_url())
        self.assertEqual(leitor.get(reverse("editorial:painel")).status_code, 302)
        self.assertEqual(leitor.post(comentario_url, {"texto": "Comentário reservado"}).status_code, 302)
        self.assertNotContains(leitor.get(pub.get_absolute_url()), "Comentário reservado")
        comentario = Comentario.objects.get()
        moderar = reverse("editorial:comentario_moderar", args=[comentario.pk])
        self.assertEqual(leitor.post(moderar, {"decisao": "aprovado"}).status_code, 302)
        self.assertEqual(self.client.post(moderar, {"decisao": "aprovado"}).status_code, 302)
        self.assertContains(leitor.get(pub.get_absolute_url()), "Comentário reservado")
        avaliar = reverse("editorial:avaliar", args=[pub.slug])
        self.assertEqual(leitor.post(avaliar, {"nota": 9}).status_code, 302)
        self.assertEqual(leitor.post(avaliar, {"nota": 10}).status_code, 302)
        self.assertEqual(Avaliacao.objects.get().nota, 10)


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False)
class SubmissaoTests(TestCase):
    def test_fluxo_fica_inativo_por_padrao(self):
        with override_settings(OWNPAPER_SUBMISSOES_ATIVAS=False):
            self.assertEqual(self.client.get(reverse("editorial:submissao_enviar")).status_code, 404)
            self.assertEqual(self.client.post(reverse("editorial:submissao_enviar"), {}).status_code, 404)

    @override_settings(OWNPAPER_SUBMISSOES_ATIVAS=True, OWNPAPER_SUBMISSOES_ORCID_OBRIGATORIO=True)
    def test_pdf_privado_ficha_limitada_ao_titular_e_conversao_em_rascunho(self):
        from io import BytesIO
        from tempfile import TemporaryDirectory

        from django.core.files.uploadedfile import SimpleUploadedFile
        from pypdf import PdfWriter

        from .leitores import SESSAO_LEITOR
        from .models import Leitor, Submissao

        pasta = TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.enterContext(override_settings(OWNPAPER_NATIVE_MEDIA_ROOT=pasta.name))
        titular = Leitor.objects.create(email="autor@example.test", nome="Autora convidada", email_verificado_em=timezone.now())
        leitor = Client()
        sessao = leitor.session
        sessao[SESSAO_LEITOR] = {"pk": titular.pk, "fim": int(timezone.now().timestamp()) + 1200}
        sessao.save()

        writer = PdfWriter()
        writer.add_blank_page(144, 72)
        buffer = BytesIO()
        writer.write(buffer)
        url = reverse("editorial:submissao_enviar")
        self.assertEqual(leitor.post(url, {
            "titulo": "Proposta de estudo", "resumo": "Resumo inicial", "orcid": "0000-0002-1825-0097",
            "consentimento": "on", "arquivo": SimpleUploadedFile("proposta.pdf", buffer.getvalue()),
        }).status_code, 302)
        item = Submissao.objects.get()
        self.assertTrue(item.arquivo.confidencial)
        link_ficha = reverse("editorial:submissao_complementar", args=[item.token])
        self.assertEqual(leitor.get(link_ficha).status_code, 404)

        admin = User.objects.create_superuser("triagem", "triagem@example.test", password=SENHA)
        entrar_verificado(self.client, admin)
        link_pdf = reverse("editorial:submissao_pdf", args=[item.pk])
        self.assertEqual(leitor.get(link_pdf).status_code, 302)
        self.assertEqual(self.client.get(link_pdf).headers["Content-Type"], "application/pdf")
        self.assertEqual(self.client.get(reverse("editorial:midia_visualizar", args=[item.arquivo_id])).status_code, 404)
        detalhe = reverse("editorial:submissao_detalhe", args=[item.pk])
        self.assertEqual(self.client.post(detalhe, {"acao": "decidir", "estado": "aceita"}).status_code, 302)
        self.assertEqual(leitor.post(link_ficha, {"nome_publico": "Nome público", "texto_final": "Texto <original>"}).status_code, 302)
        self.assertEqual(self.client.post(detalhe, {"acao": "converter"}).status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.estado, "convertida")
        self.assertIsNone(item.publicacao.versao_publica_id)
        self.assertEqual(item.publicacao.versao_atual.autor.leitor_id, titular.pk)
        self.assertIn("&lt;original&gt;", item.publicacao.versao_atual.corpo)
        self.assertEqual(Client().get(item.publicacao.get_absolute_url()).status_code, 404)


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False, OWNPAPER_QUIZ_REQUER_LOGIN=False)
class QuizTests(TestCase):
    def test_pergunta_reutilizavel_sessao_isolada_e_contagem_consistente(self):
        from .models import OpcaoQuiz, PerguntaQuiz, RespostaQuiz, SessaoQuiz

        superuser = User.objects.create_superuser("quiz-gestao", "quiz@example.test", password=SENHA)
        entrar_verificado(self.client, superuser)
        nova = reverse("editorial:quiz_pergunta_nova")
        res = self.client.post(nova, {
            "enunciado": "Marque as duas opções pares", "explicacao": "Números pares são múltiplos de dois.",
            "exigir_todas_corretas": "on",
            "opcoes-TOTAL_FORMS": 3, "opcoes-INITIAL_FORMS": 0,
            "opcoes-0-texto": "Dois", "opcoes-0-correta": "on",
            "opcoes-1-texto": "Quatro", "opcoes-1-correta": "on",
            "opcoes-2-texto": "Cinco",
        })
        self.assertEqual(res.status_code, 302)
        self.assertContains(self.client.get(res.url), "Marque as duas")
        pergunta = PerguntaQuiz.objects.get()
        for i in range(2):
            nova = PerguntaQuiz.objects.create(enunciado=f"Questão {i}", estado="aprovada")
            OpcaoQuiz.objects.create(pergunta=nova, texto="correta", correta=True)
            OpcaoQuiz.objects.create(pergunta=nova, texto="falsa", ordem=1)
        self.assertEqual(pergunta.opcoes.filter(correta=True).count(), 2)
        visitante = Client()
        inicio = visitante.post(reverse("editorial:quiz_estudo"), {"quantidade": 5})
        self.assertEqual(inicio.status_code, 302)
        self.assertEqual(Client().get(inicio.url).status_code, 404)
        sessao = SessaoQuiz.objects.get()
        opcao_correta = [i for i, opcao in enumerate(sessao.questoes[0]["opcoes"]) if opcao["correta"]]
        self.assertEqual(visitante.post(inicio.url, {"acao": "responder", "indice": 0, "escolha": opcao_correta}).status_code, 302)
        self.assertEqual(visitante.post(inicio.url, {"acao": "pular", "indice": 0}).status_code, 302)
        self.assertEqual(RespostaQuiz.objects.count(), 1)
        self.assertEqual(visitante.post(inicio.url, {"acao": "pular", "indice": 1}).status_code, 302)
        self.assertEqual(visitante.post(inicio.url, {"acao": "finalizar", "indice": 2}).status_code, 302)
        resultado = visitante.get(inicio.url)
        self.assertContains(resultado, "1 acertos, 0 erros e 2 puladas.")
        self.assertEqual(resultado.context["resultado"]["percentual"], 33.33)


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False)
class BackupTests(TestCase):
    def test_backup_preserva_hash_e_tem_restauracao_extracao_segura(self):
        import zipfile
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from .auditoria import registrar
        from .backups import preparar_restauracao, processar, validar
        from .models import Backup

        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        raiz = Path(temp.name)
        self.enterContext(override_settings(
            OWNPAPER_NATIVE_BACKUP_ROOT=raiz / "backups",
            OWNPAPER_BACKUP_WEBDAV_URL="",
        ))
        admin = User.objects.create_superuser("admin-backup", "backup@example.test", password=SENHA)
        entrar_verificado(self.client, admin)
        with patch("editorial.auditoria.timezone.now", return_value=timezone.now().replace(microsecond=123456)):
            evento = registrar("evento_antes_do_backup", usuario=admin)
        self.assertEqual(self.client.post(reverse("editorial:backups"), {"inclui_midia": "on"}).status_code, 302)
        processar()
        item = Backup.objects.get()
        self.assertEqual(item.situacao, "concluido")
        self.assertGreater(item.tamanho, 0)
        arquivo = raiz / "backups" / item.nome_arquivo
        self.assertEqual(arquivo.stat().st_mode & 0o777, 0o600)
        self.assertEqual(len(validar(arquivo, item.sha256)["sha256"]), 1)
        extraido = raiz / "release"
        preparar_restauracao(arquivo, extraido, item.sha256)
        dados = json.loads((extraido / "dados.json").read_text())
        registro = next(d for d in dados if d["model"] == "editorial.auditlog" and d["pk"] == evento.pk)
        self.assertEqual(registro["fields"]["criado_em"], evento.criado_em.isoformat())
        download = reverse("editorial:backup_baixar", args=[item.pk])
        self.assertEqual(Client().get(download).status_code, 302)
        self.assertEqual(self.client.get(download).headers["Content-Type"], "application/zip")
        with self.assertRaises(FileExistsError):
            preparar_restauracao(arquivo, extraido)
        variante = raiz / "invalido.zip"
        with zipfile.ZipFile(variante, "w") as pacote:
            pacote.writestr("manifesto.json", "{}")
            pacote.writestr("../fora", "conteúdo fictício")
        with self.assertRaises(ValidationError):
            preparar_restauracao(variante, raiz / "deve-falhar")
        self.assertFalse((raiz / "deve-falhar").exists())


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False)
class NavegacaoPainelTests(TestCase):
    @override_settings(OWNPAPER_SITE_NAME="OwnPaper")
    def test_marca_padrao_e_abertura_do_grupo_da_pagina_atual(self):
        from .models import ConfiguracaoSite

        ConfiguracaoSite.objects.create(pk=1, nome_site="Novo projeto")
        admin = User.objects.create_superuser("gestora-menu", password=SENHA)
        entrar_verificado(self.client, admin)
        painel = self.client.get(reverse("editorial:backups"))
        self.assertContains(painel, "<strong>OwnPaper</strong>", html=True)
        self.assertNotContains(painel, "Novo projeto")
        self.assertContains(painel, 'name="grupos-painel" open="open"', count=1)
        self.assertEqual([grupo["rotulo"] for grupo in painel.context["grupos_painel"] if grupo["atual"]], ["Operação"])
        self.assertContains(Client().get(reverse("editorial:home")), "Novo projeto")

    def test_menu_do_autor_preserva_acessos_por_papel(self):
        autor = User.objects.create_user("autora-menu", password=SENHA, is_staff=True)
        autor.groups.add(Group.objects.get_or_create(name=GRUPO_AUTOR)[0])
        entrar_verificado(self.client, autor)
        resposta = self.client.get(reverse("editorial:taxonomias", args=["tag"]))
        grupos = resposta.context["grupos_painel"]
        self.assertEqual([grupo["rotulo"] for grupo in grupos], ["Editorial", "Acervo"])
        self.assertEqual([item["rotulo"] for grupo in grupos for item in grupo["links"] if item["atual"]], ["Tags"])
        self.assertContains(resposta, 'aria-labelledby="preferencias-painel"')
        self.assertContains(resposta, reverse("editorial:conta"))
        self.assertNotContains(resposta, reverse("editorial:usuarios"))


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False)
class SiteConfigurationTests(TestCase):
    @override_settings(PUBLIC_BASE_URL="https://revista.example.test")
    def test_urls_legadas_de_login_apoio_e_robots(self):
        self.assertRedirects(
            self.client.get("/admin/login/?next=/admin/"),
            "/account/login/?next=/admin/", fetch_redirect_response=False,
        )
        self.assertRedirects(self.client.get("/apoio/"), "/")
        robots = self.client.get("/robots.txt")
        self.assertEqual(robots.headers["Content-Type"], "text/plain; charset=utf-8")
        self.assertContains(robots, "Disallow: /admin/")
        self.assertContains(robots, "Sitemap: https://revista.example.test/sitemap.xml")

    def test_identidade_menu_manuntencao_e_redirecionamentos(self):
        from .models import ConfiguracaoSite

        user = User.objects.create_superuser("site-admin", "site@example.test", password=SENHA)
        entrar_verificado(self.client, user)
        url = reverse("editorial:configuracao")
        dados = {
            "nome_site": "Revista independente", "home_quantidade": 5, "titulo_home": "Capa personalizável",
            "introducao_home": "<p>Introdução</p><script>indevido</script>", "rodape": "<p>Rodapé próprio</p>",
        }
        self.assertEqual(self.client.post(url, dados).status_code, 302)
        self.assertEqual(ConfiguracaoSite.objects.count(), 1)
        visitante = Client()
        self.assertContains(visitante.get("/"), "Revista independente")
        self.assertNotContains(visitante.get("/"), "indevido")
        self.assertContains(visitante.get("/"), "Rodapé próprio")

        novo_menu = reverse("editorial:config_novo", args=["menu"])
        self.assertEqual(self.client.post(novo_menu, {
            "rotulo": "Página inicial", "destino": "/", "ordem": 1, "ativo": "on",
        }).status_code, 302)
        self.assertContains(visitante.get("/"), "Página inicial")
        novo_redirect = reverse("editorial:config_novo", args=["redirecionamentos"])
        self.assertEqual(self.client.post(novo_redirect, {
            "origem": "/antiga/", "destino": "/nova/", "permanente": "on",
        }).status_code, 302)
        antigo = visitante.get("/antiga/")
        self.assertEqual((antigo.status_code, antigo.url), (301, "/nova/"))
        tentativa = self.client.post(novo_redirect, {
            "origem": "/nova/", "destino": "/antiga/", "permanente": "on",
        })
        self.assertContains(tentativa, "cria um ciclo")

        self.assertEqual(self.client.post(url, {**dados, "modo_manutencao": "on"}).status_code, 302)
        self.assertEqual(visitante.get("/").status_code, 503)
        self.assertEqual(visitante.get("/account/login/").status_code, 200)
        self.assertEqual(self.client.get(reverse("editorial:painel")).status_code, 200)
        self.assertEqual(self.client.get("/").status_code, 200)


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False)
class BuscaPainelTests(TestCase):
    def test_busca_preserva_escopo_das_publicacoes_por_autor(self):
        autor = User.objects.create_user("autora-busca", is_staff=True)
        outro = User.objects.create_user("outro-autor", is_staff=True)
        grupo = Group.objects.create(name=GRUPO_AUTOR)
        autor.groups.add(grupo)
        outro.groups.add(grupo)
        cliente_autora, cliente_outro = Client(), Client()
        entrar_verificado(cliente_autora, autor)
        entrar_verificado(cliente_outro, outro)
        nova = reverse("editorial:criar_publicacao")
        for cliente, titulo, slug in (
            (cliente_autora, "Rascunho próprio", "proprio"),
            (cliente_outro, "Rascunho de outra pessoa", "outro"),
        ):
            self.assertEqual(cliente.post(nova, {"titulo": titulo, "corpo": "<p>Conteúdo</p>", "slug": slug}).status_code, 302)
        busca = reverse("editorial:busca_painel")
        res = cliente_autora.get(busca, {"q": "Rascunho"})
        self.assertContains(res, "Rascunho próprio")
        self.assertNotContains(res, "Rascunho de outra pessoa")

    def test_busca_cobre_o_site_e_preserva_rascunhos_e_registros_inativos(self):
        from .models import AutorRegistro, ConfiguracaoSite, PaginaInstitucional, RegistroIndexador, VersaoInstitucional, VersaoPublicacao

        autora = User.objects.create_user("autora-site", is_staff=True)
        outra = User.objects.create_user("outra-editora", is_staff=True)
        autora.groups.add(Group.objects.create(name=GRUPO_AUTOR))
        entrar_verificado(self.client, autora)

        materia = Publicacao.objects.create(slug="materia", responsavel=outra, publicada_em=timezone.now())
        materia.versao_publica = VersaoPublicacao.objects.create(publicacao=materia, titulo="Matéria publicada", corpo="<p>Cartografia</p>")
        materia.versao_atual = VersaoPublicacao.objects.create(publicacao=materia, titulo="Título privado", corpo="<p>Traço reservado</p>")
        materia.save()

        pagina = PaginaInstitucional.objects.create(caminho="colecao")
        pagina.versao_publica = VersaoInstitucional.objects.create(pagina=pagina, titulo="Coleção", corpo="<p>Cartografia</p>")
        pagina.versao_atual = VersaoInstitucional.objects.create(pagina=pagina, titulo="Versão privada", corpo="<p>Traço reservado</p>")
        pagina.save()

        registro = RegistroIndexador.objects.create(slug="registro-aberto", titulo="Livro indexado")
        AutorRegistro.objects.create(registro=registro, nome="Instituto de Cartografia")
        RegistroIndexador.objects.create(slug="oculto", titulo="Livro inativo", resumo="Cartografia", ativo=False)
        ConfiguracaoSite.objects.create(pk=1, paginas_funcionais={
            "indexador": {"titulo": "Biblioteca", "introducao": "<p>Cartografia</p>"},
        })

        rota = reverse("editorial:busca_painel")
        res = self.client.get(rota, {"q": "cartografia"})
        for caminho in (materia.get_absolute_url(), pagina.get_absolute_url(), registro.get_absolute_url(), "/indexador/"):
            self.assertContains(res, f'href="{caminho}"')
        self.assertNotContains(res, reverse("editorial:detalhe_painel", args=[materia.pk]))
        self.assertNotContains(res, "Livro inativo")
        self.assertContains(self.client.get(rota, {"q": "Traço reservado"}), "Nenhum resultado encontrado.")


class ConsentimentoTests(TestCase):
    def test_metricas_respeitam_escolha_e_contam_uma_visita_por_pagina_e_dia(self):
        from .models import VisitaPublica

        visitante = Client()
        url = reverse("editorial:preferencias_privacidade")
        self.assertContains(visitante.get("/"), "Apenas essenciais")
        self.assertFalse(VisitaPublica.objects.exists())
        self.assertEqual(visitante.post(url, {"escolha": "essencial", "next": "/"}).status_code, 303)
        visitante.get("/")
        self.assertFalse(VisitaPublica.objects.exists())
        self.assertEqual(visitante.post(url, {"escolha": "todos", "next": "/"}).status_code, 303)
        for _ in range(2):
            visitante.get("/")
        self.assertEqual(VisitaPublica.objects.filter(caminho="/").count(), 1)
        visitante.get("/publicacoes/")
        self.assertEqual(VisitaPublica.objects.count(), 2)
        visitante.post(url, {"escolha": "essencial"})
        visitante.get("/contato/")
        self.assertEqual(VisitaPublica.objects.count(), 2)


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False)
class ComplementoTests(TestCase):
    def test_editor_salva_rascunho_com_formularios_opcionais_vazios(self):
        gestora = User.objects.create_superuser("editora-notas", "notas@example.test", password=SENHA)
        entrar_verificado(self.client, gestora)
        url = reverse("editorial:criar_publicacao")
        self.assertContains(self.client.get(url), '<option value="" selected>Selecione um tipo</option>', html=True)
        resposta = self.client.post(url, {
            "titulo": "Rascunho sem notas", "slug": "rascunho-sem-notas", "corpo": "<p>Corpo.</p>",
            "complementos-TOTAL_FORMS": 2, "complementos-INITIAL_FORMS": 0,
            "complementos-0-tipo": "", "complementos-1-tipo": "",
            "idiomas-TOTAL_FORMS": 1, "idiomas-INITIAL_FORMS": 0,
        })
        self.assertEqual(resposta.status_code, 302)
        versao = Publicacao.objects.get().versao_atual
        self.assertEqual(versao.complementos, [])
        self.assertEqual(versao.idiomas, [])

    def test_complemento_e_ancora_ficam_presos_a_versao_correta(self):
        gestora = User.objects.create_superuser("auxiliar", "auxiliar@example.test", password=SENHA)
        entrar_verificado(self.client, gestora)
        res = self.client.post(reverse("editorial:criar_publicacao"), {
            "titulo": "Artigo com notas", "slug": "artigo-com-notas", "corpo": "<p>[[a:bloco]]Ver [[n:nota]].</p>",
            "complementos-TOTAL_FORMS": 1, "complementos-INITIAL_FORMS": 0,
            "complementos-0-tipo": "n", "complementos-0-marcadores": "nota",
            "complementos-0-titulo": "Nota do artigo", "complementos-0-texto": "<p>Explicação.</p><script>indevido</script>",
        })
        self.assertEqual(res.status_code, 302)
        pub = Publicacao.objects.get()
        self.assertEqual(self.client.post(res.url, {"acao": "publicar", "versao": pub.versao_atual_id}).status_code, 302)
        site = Client().get(pub.get_absolute_url())
        self.assertContains(site, 'id="bloco"')
        self.assertContains(site, 'href="#complemento-1"')
        self.assertContains(site, "<p>Explicação.</p>")
        self.assertNotContains(site, "indevido")


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False)
class PublicacaoPdfTests(TestCase):
    def test_pdf_incorpora_imagens_aprovadas_do_volume_privado(self):
        from io import BytesIO
        from tempfile import TemporaryDirectory

        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image
        from pypdf import PdfReader

        from .midias import receber

        pasta = TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.enterContext(override_settings(OWNPAPER_NATIVE_MEDIA_ROOT=pasta.name))
        admin = User.objects.create_superuser("editora-imagens", "imagens@example.test", password=SENHA)
        entrar_verificado(self.client, admin)
        png = BytesIO()
        Image.new("RGB", (32, 20), "blue").save(png, format="PNG")
        anexo = receber(admin, SimpleUploadedFile("figura.png", png.getvalue()), "Figura", "imagem")
        anexo.situacao = "aprovada"
        anexo.save(update_fields=["situacao"])
        rascunho = self.client.post(reverse("editorial:criar_publicacao"), {
            "slug": "figura", "titulo": "Artigo com figura", "corpo": f"<p>[[m:{anexo.pk}]]</p>", "anexos": [anexo.pk],
        })
        pub = Publicacao.objects.get()
        self.assertEqual(self.client.post(rascunho.url, {"acao": "publicar", "versao": pub.versao_atual_id}).status_code, 302)
        resposta = Client().get(reverse("editorial:publicacao_pdf", args=[pub.pk]))
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(sum(len(pagina.images) for pagina in PdfReader(BytesIO(resposta.content)).pages), 2)

    def test_pdf_usa_so_a_versao_publicada(self):
        from io import BytesIO

        from pypdf import PdfReader

        admin = User.objects.create_superuser("editora-pdf", "pdf@example.test", password=SENHA)
        entrar_verificado(self.client, admin)
        nova = self.client.post(reverse("editorial:criar_publicacao"), {
            "slug": "pdf", "titulo": "Texto da edição", "corpo": "<p>Conteúdo público</p>",
        })
        pub = Publicacao.objects.get()
        pdf = reverse("editorial:publicacao_pdf", args=[pub.pk])
        self.assertEqual(Client().get(pdf).status_code, 404)
        self.assertEqual(self.client.post(nova.url, {"acao": "publicar", "versao": pub.versao_atual_id}).status_code, 302)
        editor = reverse("editorial:editar_publicacao", args=[pub.pk])
        self.assertEqual(self.client.post(editor, {
            "versao": pub.versao_atual_id, "titulo": "Rascunho privado", "corpo": "<p>Reserva</p>",
        }).status_code, 302)
        res = Client().get(pdf)
        self.assertEqual(res.headers["Content-Type"], "application/pdf")
        texto = PdfReader(BytesIO(res.content)).pages[0].extract_text()
        self.assertIn("Texto da edição", texto)
        self.assertIn("Conteúdo público", texto)
        self.assertNotIn("Rascunho privado", texto)


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False)
class IdiomasTests(TestCase):
    def test_idioma_publicado_respeita_canonical_e_exibe_traducao(self):
        editora = User.objects.create_superuser("editora-traducao", "idiomas@example.test", password=SENHA)
        entrar_verificado(self.client, editora)
        res = self.client.post(reverse("editorial:criar_publicacao"), {
            "titulo": "Título em português", "slug": "artigo-bilingue", "corpo": "<p>Português</p>",
            "idiomas-TOTAL_FORMS": 1, "idiomas-INITIAL_FORMS": 0,
            "idiomas-0-codigo": "EN", "idiomas-0-rotulo": "English",
            "idiomas-0-titulo": "Published translation", "idiomas-0-corpo": "<p>English text</p>",
        })
        self.assertEqual(res.status_code, 302)
        pub = Publicacao.objects.get()
        self.assertEqual(self.client.post(res.url, {"acao": "publicar", "versao": pub.versao_atual_id}).status_code, 302)
        url = pub.get_absolute_url()
        self.assertContains(Client().get(url), "Título em português")
        traducao = Client().get(url, {"idioma": "en"})
        self.assertContains(traducao, 'lang="en"')
        self.assertContains(traducao, "Published translation")
        self.assertContains(traducao, f'<link rel="canonical" href="http://localhost:8000{url}?idioma=en">')


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class PrivacidadeDadosTests(TestCase):
    def test_exporta_so_o_email_confirmado_e_exclusao_tem_prazo(self):
        from django.core import mail

        from .dados_pessoais import processar
        from .envios import processar_fila
        from .models import InscritoNewsletter, Leitor, MensagemContato, PedidoPrivacidade

        email = "titular@example.test"
        Leitor.objects.create(email=email, nome="Titular", email_verificado_em=timezone.now())
        InscritoNewsletter.objects.create(email=email, ativo=True, consentimento=True)
        MensagemContato.objects.create(email=email, nome="Titular", mensagem="Minha mensagem")
        MensagemContato.objects.create(email="outra@example.test", nome="Outra pessoa", mensagem="Mensagem de outra pessoa")
        url = reverse("editorial:pedido_privacidade")
        self.assertEqual(self.client.post(url, {"email": email, "tipo": "exportar"}).status_code, 302)
        self.assertEqual(processar_fila(), 1)
        link = urlsplit(mail.outbox[-1].body.splitlines()[-1]).path
        self.assertNotContains(self.client.get(link), "Minha mensagem")
        res = self.client.post(link)
        self.assertIn("attachment", res.headers["Content-Disposition"])
        self.assertContains(res, "Minha mensagem")
        self.assertNotContains(res, "Mensagem de outra pessoa")
        self.assertContains(self.client.post(link), "já foi utilizado")
        self.assertEqual(self.client.post(url, {"email": email, "tipo": "excluir"}).status_code, 302)
        self.assertEqual(processar_fila(), 1)
        excluir = urlsplit(mail.outbox[-1].body.splitlines()[-1]).path
        self.assertEqual(self.client.post(excluir).status_code, 302)
        pedido = PedidoPrivacidade.objects.get(tipo="excluir")
        self.assertEqual(processar(), 0)
        with patch("editorial.dados_pessoais.timezone.now", return_value=pedido.executar_apos + timedelta(minutes=1)):
            self.assertEqual(processar(), 1)
        self.assertFalse(Leitor.objects.filter(email=email).exists())
        self.assertFalse(InscritoNewsletter.objects.filter(email=email).exists())
        self.assertFalse(MensagemContato.objects.filter(email=email).exists())
        self.assertTrue(MensagemContato.objects.filter(email="outra@example.test").exists())
