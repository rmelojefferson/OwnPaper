import base64
import csv
import io
import json
import re
from datetime import date, timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.conf import settings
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
        finalizacao = self.client.get(res.url)
        self.assertContains(finalizacao, "Guarde este código")
        self.assertTrue(PerfilPainel.objects.get(usuario=self.user).codigo_recuperacao_hash)
        self.assertNotContains(self.client.get(res.url), "Guarde este código")
        termos = reverse("editorial:termos")
        self.assertRedirects(self.client.get(painel), termos + "?next=%2Fadmin%2F", fetch_redirect_response=False)
        res = self.client.post(termos, {"aceitou": "on", "next": "https://exemplo.invalid/"}, follow=True)
        self.assertEqual(res.redirect_chain, [(painel, 303)])
        self.assertContains(res, "Visão geral")
        self.assertTrue(PerfilPainel.objects.get(usuario=self.user).aceitou_termos_atuais())
        self.assertIn("text/html", res.headers["Content-Type"])

    def test_troca_autenticador_valida_novo_dispositivo_e_invalida_codigo_antigo(self):
        from .recuperacao import TROCA, emitir_codigo

        antigo = TOTPDevice.objects.create(user=self.user, name="anterior")
        codigo_recuperacao = emitir_codigo(self.user)
        url = reverse("two_factor:trocar_autenticador")
        dados = {"username": self.user.username, "password": SENHA, "codigo": codigo_recuperacao}
        self.assertRedirects(self.client.post(url, dados), url)
        self.assertTrue(TOTPDevice.objects.filter(pk=antigo.pk).exists())
        chave = bytes.fromhex(self.client.session[TROCA]["chave"])
        resposta = self.client.post(url, {"codigo": f"{totp(chave):06d}"})
        self.assertRedirects(resposta, reverse("two_factor:setup_complete"), fetch_redirect_response=False)
        self.assertFalse(TOTPDevice.objects.filter(pk=antigo.pk).exists())
        self.assertContains(self.client.get(resposta.url), "Guarde este código")
        self.assertContains(Client().post(url, dados), "Não foi possível validar")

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

    def test_data_publica_permanece_e_so_mostra_atualizacao_da_versao_publicada(self):
        passado = timezone.localdate() - timedelta(days=1)
        criar = reverse("editorial:criar_publicacao")
        self.assertContains(self.autor_client.post(criar, self._dados(data_editorial=passado)), "data futura")
        pub, url = self._nova_publicacao()
        self.assertEqual(self._acao(self.admin_client, url, pub, "publicar").status_code, 302)
        pub.refresh_from_db()
        data_original = pub.publicada_em
        self.assertIsNone(pub.atualizada_publicamente_em)
        self.assertNotContains(self.client.get(pub.get_absolute_url()), "Atualizado em:")
        self.assertEqual(self._acao(self.admin_client, url, pub, "despublicar").status_code, 302)
        pub.refresh_from_db()
        self.assertEqual(pub.publicada_em, data_original)
        editar = reverse("editorial:editar_publicacao", args=[pub.pk])
        self.assertEqual(self.autor_client.post(
            editar, self._dados(titulo="Versão mais recente", data_editorial=passado, versao=pub.versao_atual_id),
        ).status_code, 302)
        pub.refresh_from_db()
        self.assertIsNone(pub.versao_atual.data_editorial)
        self.assertEqual(self._acao(self.admin_client, url, pub, "publicar").status_code, 302)
        pub.refresh_from_db()
        self.assertEqual(pub.publicada_em, data_original)
        self.assertGreater(pub.atualizada_publicamente_em, data_original)
        self.assertContains(self.client.get(pub.get_absolute_url()), "Atualizado em:")

    @override_settings(OWNPAPER_SEO_OLLAMA_URL="http://ollama:11434")
    def test_sugestao_seo_requer_permissao_e_nao_altera_rascunho(self):
        from .models import SugestaoSEO
        from .seo import processar_sugestao

        pub, _ = self._nova_publicacao()
        url = reverse("editorial:sugestao_seo")
        dados = {"publicacao": pub.pk, "titulo": "Texto inicial", "resumo": "<p>Uma síntese</p>"}
        self.assertEqual(Client().post(url, dados).status_code, 302)
        with patch("editorial.seo.sugerir", return_value={"titulo": "Sugestão", "descricao": "Descrição curta"}) as sugerir:
            res = self.autor_client.post(url, dados)
            self.assertEqual(res.status_code, 202)
            consulta = res.json()["consulta"]
            sugerir.assert_not_called()
            self.assertEqual(self.admin_client.get(consulta).status_code, 404)
            self.assertEqual(self.autor_client.get(consulta).json(), {"estado": "pendente"})
            self.assertEqual(self.autor_client.post(url, dados).status_code, 429)
            self.assertTrue(processar_sugestao())
        self.assertEqual(self.autor_client.get(consulta).json(), {"estado": "concluida", "titulo": "Sugestão", "descricao": "Descrição curta"})
        sugerir.assert_called_once_with(titulo="Texto inicial", resumo="Uma síntese", corpo="")
        self.assertEqual(SugestaoSEO.objects.get().entrada, {})
        self.assertEqual(pub.versao_atual.seo_titulo, "")

        consulta = self.autor_client.post(url, dados).json()["consulta"]
        with patch("editorial.seo.sugerir", side_effect=TimeoutError):
            self.assertTrue(processar_sugestao())
        self.assertEqual(self.autor_client.get(consulta).json(), {"estado": "falhou"})

    @override_settings(OWNPAPER_SEO_OLLAMA_URL="http://ollama:11434")
    def test_sugestao_individual_usa_o_texto_e_mantem_cada_campo_independente(self):
        from .seo import processar_sugestao

        pub, _ = self._nova_publicacao()
        editor = self.autor_client.get(reverse("editorial:editar_publicacao", args=[pub.pk]))
        self.assertContains(editor, "Gerar sugestão por IA", count=3)
        url = reverse("editorial:sugestao_seo")
        dados = {
            "publicacao": pub.pk, "titulo": "Leitura na escola", "resumo": "Rodas de leitura",
            "corpo": "<p>Participação das crianças</p><p>Atividades de literatura infantil</p>",
        }
        self.assertEqual(self.autor_client.post(url, {**dados, "campo": "corpo"}).status_code, 400)
        for campo, bruto, esperado in (
            ("seo_titulo", "Leitura na escola", "Leitura na escola"),
            ("seo_descricao", "Crianças participaram de rodas de leitura.", "Crianças participaram de rodas de leitura."),
            ("palavras_chave", "1. Rodas de leitura\n2. ESCOLA\n3. escola\n4. <b>literatura infantil</b>\n5. conclusão inventada",
             "Rodas de leitura, ESCOLA, literatura infantil"),
        ):
            with self.subTest(campo=campo):
                self.assertContains(editor, f'data-seo-campo="{campo}"')
                pedido = self.autor_client.post(url, {**dados, "campo": campo})
                self.assertEqual(pedido.status_code, 202)
                consulta = pedido.json()["consulta"]
                resposta = io.BytesIO(json.dumps({"response": bruto}).encode())
                with patch("editorial.seo.build_opener") as sessao:
                    abrir = sessao.return_value.open
                    abrir.return_value = resposta
                    self.assertTrue(processar_sugestao())
                    requisicao = json.loads(abrir.call_args.args[0].data)
                    self.assertNotIn("format", requisicao)
                    self.assertIn("Participação das crianças Atividades de literatura infantil", requisicao["prompt"])
                self.assertEqual(self.autor_client.get(consulta).json(), {"estado": "concluida", "campo": campo, "valor": esperado})
        pub.versao_atual.refresh_from_db()
        self.assertFalse(pub.versao_atual.seo_titulo or pub.versao_atual.seo_descricao or pub.versao_atual.palavras_chave)

    @override_settings(OWNPAPER_SEO_OLLAMA_URL="http://ollama:11434")
    def test_sugestao_seo_preserva_conclusao_e_rejeita_numero_ausente_da_materia(self):
        from .seo import _contexto_corpo, sugerir

        inicio = "<p>O estudo observou duas escolas.</p>"
        fim = "<h2>Conclusão</h2><p>O relatório registrou 14 segundos de travessia.</p>"
        corpo = _contexto_corpo(inicio + "<p>Descrição da coleta e das observações.</p>" * 90 + fim)
        self.assertLessEqual(len(corpo), 2200)
        self.assertIn("O estudo observou duas escolas.", corpo)
        self.assertIn("Conclusão O relatório registrou 14 segundos de travessia.", corpo)
        resumo = "A extensão provisória de calçada reduziu a distância de travessia no entorno de duas escolas."
        bruto = io.BytesIO(json.dumps({"response": "A travessia durou 99 segundos."}).encode())
        with patch("editorial.seo.build_opener") as sessao:
            sessao.return_value.open.return_value = bruto
            esperado = {
                "campo": "seo_descricao", "valor": resumo, "extrativa": True,
            }
            self.assertEqual(sugerir("Travessia escolar", resumo, corpo, campo="seo_descricao"), esperado)
            sessao.return_value.open.side_effect = TimeoutError
            self.assertEqual(sugerir("Travessia escolar", resumo, corpo, campo="seo_descricao"), esperado)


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

    def test_cadastro_manual_preserva_endereco_e_impede_doi_repetido(self):
        from .models import RegistroIndexador

        novo = reverse("editorial:indexador_novo")
        dados = {
            "titulo": "Registro manual", "doi": "10.0000/exemplo", "ativo": "on",
            "autores-TOTAL_FORMS": 1, "autores-INITIAL_FORMS": 0,
            "autores-0-nome": "Autor de teste", "autores-0-ordem": 0,
        }
        self.assertEqual(self.client.post(novo, dados).status_code, 302)
        registro = RegistroIndexador.objects.get()
        self.assertEqual(registro.autores.get().nome, "Autor de teste")
        self.assertContains(self.client.get(registro.get_absolute_url()), "Registro manual")
        self.assertContains(self.client.post(novo, {**dados, "doi": "10.0000/EXEMPLO"}), "Já existe um registro com este DOI")

        edicao = reverse("editorial:indexador_editar", args=[registro.pk])
        dados.update({
            "titulo": "Título revisto", "versao": registro.atualizado_em.isoformat(), "ativo": "",
            "autores-INITIAL_FORMS": 1, "autores-0-id": registro.autores.get().pk,
        })
        self.assertEqual(self.client.post(edicao, dados).status_code, 302)
        self.assertContains(self.client.post(edicao, dados), "O registro mudou")
        registro.refresh_from_db()
        self.assertEqual(registro.slug, "registro-manual")
        self.assertEqual(Client().get(registro.get_absolute_url()).status_code, 404)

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
    def test_leitor_recebe_papel_no_mesmo_cadastro_e_mantem_primeiro_acesso(self):
        from .leitores import _identificar

        leitor = _identificar("pessoa@example.test", perfil={"nome": "Pessoa", "nome_usuario": "pessoa"})
        usuario = leitor.usuario
        admin = User.objects.create_superuser("admin-contas", "admin@example.test", password=SENHA)
        entrar_verificado(self.client, admin)
        dados = {"nome": "Pessoa", "username": "pessoa", "email": "PESSOA@example.test", "papeis": [GRUPO_REVISOR], "ativo": "on"}
        self.assertContains(self.client.post(reverse("editorial:usuario_novo"), dados), "Este e-mail já possui uma conta.")
        editar = reverse("editorial:usuario_editar", args=[usuario.pk])
        self.assertRedirects(self.client.post(editar, dados), editar)
        usuario.refresh_from_db()
        self.assertEqual(usuario.email, leitor.email)
        self.assertTrue(usuario.is_active and usuario.is_staff)
        self.assertEqual(usuario.groups.get().name, GRUPO_REVISOR)
        self.assertFalse(usuario.has_usable_password())
        self.assertContains(self.client.post(editar, {"acao": "emitir"}), "Link privado de acesso")
        self.assertEqual(User.objects.filter(email__iexact=leitor.email).count(), 1)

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
    def test_superusuario_tambem_aceita_a_propria_coautoria_e_leitor_responde_a_sua(self):
        from .leitores import SESSAO_LEITOR
        from .models import Coautoria, Leitor
        from .publicacao import publicar

        gestora = User.objects.create_superuser("gestora-convidada", "gestora@example.test", password=SENHA)
        usuaria = User.objects.create_user("leitoraconvidada", "leitora@example.test")
        leitora = Leitor.objects.create(
            usuario=usuaria, email=usuaria.email, nome="Leitora", nome_usuario=usuaria.username, email_verificado_em=timezone.now(),
        )
        perfis = [
            Autor.objects.create(usuario=gestora, slug="ficha-gestora", nome_completo="Gestora"),
            Autor.objects.create(leitor=leitora, slug="ficha-leitora", nome_completo="Leitora"),
        ]
        entrar_verificado(self.client, gestora)
        criado = self.client.post(reverse("editorial:criar_publicacao"), {
            "titulo": "Artigo com duas convidadas", "slug": "dois-aceites",
            "corpo": "<p>Corpo do artigo</p>", "coautores": [item.pk for item in perfis],
        })
        materia = Publicacao.objects.get(slug="dois-aceites")
        convites = {item.autor_id: item for item in materia.versao_atual.coautorias.all()}
        self.assertEqual({item.estado for item in convites.values()}, {Coautoria.Estado.PENDENTE})
        with self.assertRaisesMessage(ValidationError, "Confirme todas as atribuições de autoria"):
            publicar(gestora, materia.pk, materia.versao_atual_id, quando=timezone.now() + timedelta(days=1))
        self.assertRedirects(self.client.post(criado.url, {
            "acao": "autoria", "versao": materia.versao_atual_id, "decisao": "confirmada",
        }), criado.url)
        self.assertFalse(materia.versao_atual.coautorias.get(autor=perfis[1]).aceite_explicito)
        cliente = Client()
        sessao = cliente.session
        sessao[SESSAO_LEITOR] = {"pk": leitora.pk, "fim": int(timezone.now().timestamp()) + 1200}
        sessao.save()
        rota = reverse("editorial:coautorias_leitor")
        self.assertContains(cliente.get(rota, {"tipo": "publicacoes"}), "Artigo com duas convidadas")
        resposta = {"origem": "publicacao", "convite": convites[perfis[0].pk].pk, "decisao": "confirmada"}
        self.assertEqual(cliente.post(rota, resposta).status_code, 403)
        resposta["convite"] = convites[perfis[1].pk].pk
        self.assertRedirects(cliente.post(rota, resposta), rota + "?tipo=publicacoes")
        self.assertEqual(set(materia.versao_atual.coautorias.values_list("aceite_explicito", flat=True)), {True})
        publicar(gestora, materia.pk, materia.versao_atual_id)
        materia.refresh_from_db()
        self.assertEqual(materia.estado, Publicacao.Estado.PUBLICADA)

    def test_agendamento_nao_publica_coautoria_sem_aceite_explicito(self):
        from .models import Coautoria, VersaoPublicacao

        materia = Publicacao.objects.create(slug="agendamento-com-coautor", estado=Publicacao.Estado.AGENDADA,
                                            programada_para=timezone.now())
        versao = VersaoPublicacao.objects.create(publicacao=materia, titulo="Agendada")
        Publicacao.objects.filter(pk=materia.pk).update(versao_atual=versao)
        pessoa = Autor.objects.create(nome_completo="Coautor", slug="coautor-sem-aceite")
        Coautoria.objects.create(versao=versao, autor=pessoa, estado=Coautoria.Estado.CONFIRMADA, decidida_em=timezone.now())
        self.assertEqual(publicar_agendadas(), 0)
        materia.refresh_from_db()
        self.assertEqual(materia.estado, Publicacao.Estado.RASCUNHO)
        self.assertIsNone(materia.versao_publica_id)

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
    def test_conexao_smtp_recusada_pode_ser_tentada_no_proximo_ciclo(self):
        from django.core import mail

        from .envios import processar_fila
        from .models import EmailFila

        envio = EmailFila.objects.create(destinatario="caixa@example.test", assunto="Teste", texto="Mensagem de teste.")
        with patch("editorial.envios.EmailMultiAlternatives.send", side_effect=ConnectionRefusedError) as enviar:
            self.assertEqual(processar_fila(), 0)
            enviar.assert_called_once()
        envio.refresh_from_db()
        self.assertEqual(envio.estado, EmailFila.Estado.PENDENTE)
        self.assertIsNotNone(envio.tentado_em)
        self.assertEqual(processar_fila(), 1)
        envio.refresh_from_db()
        self.assertEqual(envio.estado, EmailFila.Estado.ENVIADO)
        self.assertEqual(len(mail.outbox), 1)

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
    def test_inscricao_direta_e_cancelamento_por_post_respeitam_consentimento(self):
        from uuid import uuid4

        from django.core import mail

        from .envios import processar_fila
        from .models import CampanhaNewsletter, EmailFila, EventoNewsletter, InscritoNewsletter

        publico = Client()
        url = reverse("editorial:newsletter")
        publico.post(url, {"acao": "inscrever", "inscrever-email": "Pessoa@Example.test"})
        self.assertFalse(InscritoNewsletter.objects.exists())
        self.assertEqual(publico.post(url, {
            "acao": "inscrever", "inscrever-email": "Pessoa@Example.test", "inscrever-consentimento": "on",
        }).status_code, 302)
        inscrito = InscritoNewsletter.objects.get()
        self.assertTrue(inscrito.ativo and inscrito.consentimento)
        self.assertEqual(inscrito.email, "pessoa@example.test")
        self.assertTrue(EventoNewsletter.objects.filter(inscrito=inscrito, tipo="inscricao_consentimento_v1").exists())
        self.assertFalse(EmailFila.objects.exists())

        admin = User.objects.create_superuser("newsletter-admin", "editor@example.test", password=SENHA)
        entrar_verificado(self.client, admin)
        ficha = reverse("editorial:newsletter_campanha_nova")
        campanha = {
            "titulo": "Boletim", "assunto": "Atualização", "corpo": "<p>Nova publicação.</p>",
            "idempotencia": uuid4(),
        }
        res = self.client.post(ficha, campanha)
        self.assertContains(res, "Revisar campanha")
        self.assertFalse(CampanhaNewsletter.objects.exists())
        revisao = {"revisao": res.context["revisao"], "acao": "enfileirar"}
        res = self.client.post(ficha, revisao)
        self.assertEqual(res.status_code, 302)
        self.assertEqual(self.client.post(ficha, revisao).status_code, 302)
        self.assertEqual(CampanhaNewsletter.objects.count(), 1)
        pendente = EmailFila.objects.get(campanha__isnull=False)
        cancelamento = urlsplit(pendente.texto.splitlines()[-1]).path
        self.assertContains(publico.get(cancelamento), "Cancelar inscrição")
        inscrito.refresh_from_db()
        self.assertTrue(inscrito.ativo)
        self.assertEqual(publico.post(cancelamento).status_code, 302)
        self.assertEqual(processar_fila(), 1)
        pendente.refresh_from_db()
        self.assertEqual(pendente.estado, "cancelado")
        self.assertEqual(len(mail.outbox), 0)
        self.assertContains(self.client.get(res.url), "Cancelados")


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False, EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class LeitoresTests(TestCase):
    @override_settings(OWNPAPER_TURNSTILE_SITE_KEY="", OWNPAPER_TURNSTILE_SECRET_KEY="")
    def test_acesso_publico_de_usuario_do_painel_reutiliza_a_mesma_conta(self):
        from .models import Leitor

        usuario = User.objects.create_user("revisor", "revisor@example.test", is_staff=True, first_name="Revisor")
        with patch("editorial.leitores.secrets.randbelow", return_value=123456):
            self.client.post(reverse("editorial:entrar_leitor"), {"email": usuario.email, "consentimento": "on"})
        resposta = self.client.post(reverse("editorial:codigo_leitor"), {"codigo": "123456"})
        self.assertRedirects(resposta, reverse("editorial:home"))
        perfil = Leitor.objects.get(usuario=usuario)
        self.assertEqual(perfil.nome_usuario, usuario.username)
        self.assertEqual(User.objects.filter(email__iexact=usuario.email).count(), 1)
        self.assertFalse(self.client.session.get("_auth_user_id"))
        self.assertEqual(self.client.get(reverse("editorial:alterar_email_leitor")).status_code, 403)

    @override_settings(OWNPAPER_TURNSTILE_SITE_KEY="", OWNPAPER_TURNSTILE_SECRET_KEY="")
    def test_email_no_perfil_so_muda_com_codigo_do_novo_endereco(self):
        from .leitores import SESSAO_LEITOR
        from .models import EmailFila, Leitor

        leitor = Leitor.objects.create(email="atual@example.test", nome="Leitora", nome_usuario="leitora",
                                       email_verificado_em=timezone.now())
        sessao = self.client.session
        sessao[SESSAO_LEITOR] = {"pk": leitor.pk, "fim": int(timezone.now().timestamp()) + 1200}
        sessao.save()
        perfil = reverse("editorial:perfil_leitor")
        url = reverse("editorial:alterar_email_leitor")
        self.assertContains(self.client.get(perfil), leitor.email)
        with patch("editorial.leitores.secrets.randbelow", return_value=123456):
            self.assertRedirects(self.client.post(url, {"email": "Novo@EXAMPLE.test"}), url + "?confirmar=1")
        leitor.refresh_from_db()
        self.assertEqual(leitor.email, "atual@example.test")
        self.assertTrue(EmailFila.objects.filter(destinatario="novo@example.test").exists())
        self.assertContains(self.client.post(url + "?confirmar=1", {"codigo": "000000"}), "Código incorreto")
        self.assertRedirects(self.client.post(url + "?confirmar=1", {"codigo": "123456"}), perfil)
        leitor.refresh_from_db()
        self.assertEqual(leitor.email, "novo@example.test")
        self.assertContains(self.client.get(perfil), "novo@example.test")

    def test_cabecalho_exibe_sessao_e_permite_sair_com_csrf(self):
        from .leitores import SESSAO_LEITOR
        from .models import Leitor

        leitor = Leitor.objects.create(
            email="cabecalho@example.test", nome="Nome completo reservado", nome_usuario="nome-publico",
            email_verificado_em=timezone.now(),
        )
        navegador = Client(enforce_csrf_checks=True)
        sessao = navegador.session
        sessao[SESSAO_LEITOR] = {"pk": leitor.pk, "fim": int((timezone.now() + timedelta(hours=1)).timestamp())}
        sessao.save()
        pagina_url = reverse("editorial:publicacoes")
        sair_url = reverse("editorial:sair_leitor")
        pagina = navegador.get(pagina_url)
        self.assertContains(pagina, "Conectado")
        self.assertContains(pagina, "nome-publico")
        self.assertContains(pagina, 'aria-label="Sair da conta de leitor"')
        self.assertNotContains(pagina, "Nome completo reservado")
        self.assertIn("Cookie", pagina.headers["Vary"])
        self.assertNotContains(Client().get(pagina_url), "nome-publico")
        self.assertEqual(navegador.get(sair_url).status_code, 405)
        self.assertEqual(navegador.post(sair_url).status_code, 403)
        csrf = navegador.cookies[settings.CSRF_COOKIE_NAME].value
        self.assertRedirects(navegador.post(sair_url, {"csrfmiddlewaretoken": csrf, "next": pagina_url}), pagina_url)
        self.assertContains(navegador.get(pagina_url), 'aria-label="Entrar como leitor"')
        self.assertNotIn(SESSAO_LEITOR, navegador.session)

    def test_codigo_de_leitor_modera_comentario_e_avalia_sem_acesso_administrativo(self):
        from django.core import mail

        from .envios import processar_fila
        from .models import Avaliacao, Comentario, EmailFila, Leitor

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
        entrar_url = reverse("editorial:entrar_leitor")
        cadastro_url = reverse("editorial:cadastro_leitor")
        self.assertNotContains(leitor.get(entrar_url), 'name="nome"')
        self.assertEqual(leitor.post(cadastro_url, {"nome": "Sem verificação"}).status_code, 302)
        res = leitor.post(entrar_url, {
            "email": "pessoa@example.test", "nome": "Nome enviado antes do código",
            "consentimento": "on", "next": pub.get_absolute_url(),
        })
        self.assertEqual(res.status_code, 302)
        self.assertFalse(Leitor.objects.exists())
        self.assertEqual(processar_fila(), 1)
        codigo = re.search(r"\b[0-9]{6}\b", mail.outbox[0].body).group()
        self.assertTrue(mail.outbox[0].subject.startswith(f"{codigo} — Código de acesso a "))
        self.assertEqual(EmailFila.objects.get().assunto, mail.outbox[0].subject.split(" — ", 1)[1])
        self.assertContains(leitor.post(res.url, {"codigo": "000000" if codigo != "000000" else "000001"}), "Código incorreto")
        cadastro = leitor.post(res.url, {"codigo": codigo})
        self.assertEqual(urlsplit(cadastro.url).path, cadastro_url)
        self.assertContains(leitor.get(cadastro.url), "Nome completo")
        self.assertFalse(Leitor.objects.exists())
        for invalido in ("Leitora 1", "Leitóra1", "Leitora_1", "Leitora-1", "@Leitora1"):
            self.assertContains(leitor.post(cadastro.url, {"nome": "Leitora de teste", "nome_usuario": invalido}),
                                "Use apenas letras de a a z e números de 0 a 9.")
        self.assertRedirects(leitor.post(cadastro.url, {"nome": "Leitora de teste", "nome_usuario": "Leitora1"}), pub.get_absolute_url())
        self.assertEqual(leitor.get(reverse("editorial:painel")).status_code, 302)
        self.assertEqual(leitor.post(comentario_url, {"texto": "Comentário reservado"}).status_code, 302)
        self.assertNotContains(leitor.get(pub.get_absolute_url()), "Comentário reservado")
        comentario = Comentario.objects.get()
        moderar = reverse("editorial:comentario_moderar", args=[comentario.pk])
        self.assertEqual(leitor.post(moderar, {"decisao": "aprovado"}).status_code, 302)
        self.assertEqual(self.client.post(moderar, {"decisao": "aprovado"}).status_code, 302)
        self.assertContains(leitor.get(pub.get_absolute_url()), "Comentário reservado")
        self.assertContains(leitor.get(pub.get_absolute_url()), "leitora1")
        self.assertNotContains(leitor.get(pub.get_absolute_url()), "Leitora de teste")
        avaliar = reverse("editorial:avaliar", args=[pub.slug])
        self.assertEqual(leitor.post(avaliar, {"nota": 9}).status_code, 302)
        self.assertEqual(leitor.post(avaliar, {"nota": 10}).status_code, 302)
        self.assertEqual(Avaliacao.objects.get().nota, 10)
        Avaliacao.objects.create(publicacao=pub, nota=6)
        for navegador in (leitor, Client()):
            pagina = navegador.get(pub.get_absolute_url())
            self.assertContains(pagina, "Média de <strong>4,0/5</strong>")
            self.assertContains(pagina, "2 votos")

        leitor.post(reverse("editorial:sair_leitor"))
        destino = pub.get_absolute_url() + "#comentarios"
        acesso = leitor.post(entrar_url + "?modal=1", {
            "email": "PESSOA@example.test", "nome": "Outro nome", "consentimento": "on", "next": destino,
        })
        self.assertEqual(processar_fila(), 1)
        codigo = re.search(r"\b[0-9]{6}\b", mail.outbox[-1].body).group()
        self.assertRedirects(leitor.post(acesso.url, {"codigo": codigo}), destino)
        self.assertEqual(list(Leitor.objects.values_list("nome", flat=True)), ["Leitora de teste"])
        self.assertEqual(Avaliacao.objects.get(autor__isnull=False).autor_id, Leitor.objects.get().pk)


class SegurancaPublicaTests(TestCase):
    def test_formularios_publicos_exigem_csrf_e_corpos_excessivos_sao_recusados_cedo(self):
        cliente = Client(enforce_csrf_checks=True)
        for nome in ("contato", "newsletter", "entrar_leitor", "preferencias_privacidade", "quiz_estudo", "pedido_privacidade"):
            with self.subTest(rota=nome):
                url = reverse(f"editorial:{nome}")
                self.assertEqual(cliente.post(url, {}).status_code, 403)
        excessivo = cliente.post(reverse("editorial:contato"), "a" * (256 * 1024 + 1), content_type="text/plain")
        self.assertEqual(excessivo.status_code, 413)

    def test_buscas_avancadas_ignoram_caracteres_invalidos_e_exportacoes_tem_limite(self):
        busca = reverse("editorial:busca")
        indexador = reverse("editorial:indexador")
        termo = {"termo_1": chr(0), "termo_2": "OwnPaper"}
        for url in (busca, indexador):
            resposta = self.client.get(url, termo)
            self.assertEqual(resposta.status_code, 200)
            self.assertEqual(resposta.context["termos"][:2], [(1, "", "and"), (2, "OwnPaper", "and")])
        exportar = reverse("editorial:indexador_exportar", args=[settings.OWNPAPER_INDEXADOR_SLUG])
        with patch("editorial.limites.timezone.now", return_value=timezone.now()):
            for tentativa in range(10):
                resposta = self.client.get(busca, {"export": "csv_all"}) if tentativa % 2 else self.client.get(exportar)
                self.assertEqual(resposta.status_code, 200)
                self.assertTrue(b"".join(resposta.streaming_content))
            bloqueio = self.client.get(exportar)
            self.assertEqual(bloqueio.status_code, 429)
            self.assertIn("Retry-After", bloqueio)

    def test_perfil_de_leitor_e_taxonomia_pendente_nao_sao_publicados_antes_da_hora(self):
        from .models import ArquivoMidia, Leitor, VersaoPublicacao

        leitor = Leitor.objects.create(email="perfil@example.test", nome="Perfil privado", email_verificado_em=timezone.now())
        imagem = ArquivoMidia.objects.create(titulo="Retrato", nome_arquivo="retrato.png", tipo="imagem",
                                            content_type="image/png", tamanho=10, situacao=ArquivoMidia.Situacao.APROVADA)
        autor = Autor.objects.create(leitor=leitor, nome_completo=leitor.nome, slug="autoria-externa", foto=imagem)
        tag = Tag.objects.create(nome="Tag em análise", slug="tag-em-analise", situacao=Tag.Situacao.PENDENTE)
        self.assertEqual(self.client.get(autor.get_absolute_url()).status_code, 404)
        with patch("editorial.midias._responder_arquivo") as resposta:
            self.assertEqual(self.client.get(reverse("editorial:midia_publica", args=[imagem.pk])).status_code, 404)
            resposta.assert_not_called()
        self.assertEqual(self.client.get(reverse("editorial:tag", args=[tag.slug])).status_code, 404)

        publicacao = Publicacao.objects.create(slug="materia-com-autoria")
        versao = VersaoPublicacao.objects.create(publicacao=publicacao, autor=autor, titulo="Matéria com autoria")
        Publicacao.objects.filter(pk=publicacao.pk).update(versao_atual=versao, versao_publica=versao, publicada_em=timezone.now())
        self.assertEqual(self.client.get(autor.get_absolute_url()).status_code, 404)
        Autor.objects.filter(pk=autor.pk).update(ficha_liberada=True, ficha_publicada_em=timezone.now())
        self.assertContains(self.client.get(autor.get_absolute_url()), "Perfil privado")


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False)
class SubmissaoTests(TestCase):
    def test_exclui_da_revisao_contas_da_autoria_mesmo_se_o_email_mudar(self):
        from .models import ArquivoMidia, CoautoriaSubmissao, Leitor, Submissao
        from .revisao_submissoes import atribuir_no_recebimento, atribuir_pares, revisores_elegiveis

        grupo = Group.objects.create(name=GRUPO_REVISOR)
        equipe = []
        for nome in ("autora", "coautora", "primeiro", "segundo"):
            usuario = User.objects.create_user(nome, f"{nome}@example.test", is_staff=True)
            usuario.groups.add(grupo)
            equipe.append(usuario)
        autora, coautora, primeiro, segundo = equipe
        admin = User.objects.create_superuser("admin-conflito")
        titular = Leitor.objects.create(usuario=autora, nome=autora.username, email="anterior@example.test",
                                       email_verificado_em=timezone.now())
        parceira = Leitor.objects.create(usuario=coautora, nome=coautora.username, email="coautora-anterior@example.test",
                                        email_verificado_em=timezone.now())
        midia = ArquivoMidia.objects.create(titulo="Original", nome_arquivo="original.pdf", tipo="documento",
                                           content_type="application/pdf", tamanho=5, confidencial=True)
        proposta = Submissao.objects.create(leitor=titular, arquivo=midia, titulo="Proposta", revisao_pares_automatica=True)
        CoautoriaSubmissao.objects.create(submissao=proposta, leitor=parceira, ordem=1)
        self.assertEqual(set(revisores_elegiveis(proposta)), {primeiro, segundo})
        for pessoa in (autora, coautora):
            with self.assertRaises(ValidationError):
                atribuir_pares(proposta.pk, admin, revisores=[pessoa, primeiro])
        atribuir_no_recebimento(proposta)
        self.assertEqual(
            set(proposta.rodadas_revisao.get().pareceres.values_list("revisor_id", flat=True)), {primeiro.pk, segundo.pk},
        )

    def test_autorias_e_acompanhamento_reutilizam_a_sessao_do_leitor(self):
        from .leitores import SESSAO_LEITOR
        from .models import ArquivoMidia, Leitor, Submissao

        leitor = Leitor.objects.create(email="autorias@example.test", nome="Autora", email_verificado_em=timezone.now())
        midia = ArquivoMidia.objects.create(titulo="Original", nome_arquivo="original.pdf", tipo="documento",
                                           content_type="application/pdf", tamanho=5, confidencial=True)
        proposta = Submissao.objects.create(leitor=leitor, arquivo=midia, titulo="Proposta em avaliação")
        acompanhamento = reverse("editorial:submissao_complementar", args=[proposta.token])
        entrada = self.client.get(acompanhamento)
        self.assertEqual(entrada.status_code, 302)
        sessao = self.client.session
        sessao[SESSAO_LEITOR] = {"pk": leitor.pk, "fim": int(timezone.now().timestamp()) + 1200}
        sessao.save()
        self.assertRedirects(self.client.get(entrada.url), acompanhamento)
        self.assertContains(self.client.get(reverse("editorial:autorias_leitor")), acompanhamento)
        self.assertContains(self.client.get(acompanhamento), "Proposta em avaliação")
        self.assertEqual(self.client.post(acompanhamento, {}).status_code, 403)

    def test_revisao_cega_restringe_identidade_e_arquivos_originais(self):
        from pathlib import Path
        from shutil import which
        from subprocess import run
        from tempfile import TemporaryDirectory

        from django.core.files.uploadedfile import SimpleUploadedFile

        from .documentos_editaveis import MIMES
        from .models import ArquivoMidia, ArquivoSubmissao, CoautoriaSubmissao, Leitor, Submissao

        if not which("pandoc"):
            self.skipTest("A preparação de manuscritos requer Pandoc.")
        pasta = TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.enterContext(override_settings(OWNPAPER_NATIVE_MEDIA_ROOT=pasta.name))
        fonte = Path(pasta.name) / "anonimo.md"
        fonte.write_text("Texto disponível para o parecer.\n")
        copia = fonte.with_suffix(".docx")
        run(["pandoc", str(fonte), "-o", str(copia)], check=True, timeout=15)
        titular = Leitor.objects.create(email="titular@example.test", nome="Titular Reservada", email_verificado_em=timezone.now())
        coautora = Leitor.objects.create(email="coautora@example.test", nome="Coautora Reservada", email_verificado_em=timezone.now())
        midia = ArquivoMidia.objects.create(titulo="Manuscrito original", nome_arquivo="original.docx",
                                           tipo="documento", content_type=MIMES["docx"], tamanho=5, confidencial=True)
        imagem = ArquivoMidia.objects.create(titulo="Imagem com identificação", nome_arquivo="original.png",
                                            tipo="imagem", content_type="image/png", tamanho=5, confidencial=True)
        proposta = Submissao.objects.create(leitor=titular, arquivo=midia, titulo="Título reservado", revisao_cega=True)
        ArquivoSubmissao.objects.create(submissao=proposta, arquivo=imagem, tipo=ArquivoSubmissao.Tipo.IMAGEM)
        CoautoriaSubmissao.objects.create(submissao=proposta, leitor=coautora, ordem=1)

        admin = User.objects.create_superuser("admin-cego", password=SENHA)
        revisor = User.objects.create_user("revisorcego", password=SENHA, is_staff=True)
        revisor.groups.add(Group.objects.get_or_create(name=GRUPO_REVISOR)[0])
        entrar_verificado(self.client, admin)
        cliente_revisor = Client()
        entrar_verificado(cliente_revisor, revisor)
        detalhe = reverse("editorial:submissao_detalhe", args=[proposta.pk])
        previa = reverse("editorial:submissao_previa", args=[proposta.pk])
        anexo = reverse("editorial:submissao_arquivo_previa", args=[proposta.pk, imagem.pk])
        self.assertContains(self.client.get(detalhe), "Ver ficha de Coautora Reservada")
        self.assertContains(self.client.get(detalhe), coautora.email)
        for url in (detalhe, reverse("editorial:submissoes_painel")):
            resposta = cliente_revisor.get(url)
            for campo in (proposta.titulo, titular.nome, coautora.nome, titular.email):
                self.assertNotContains(resposta, campo)
        self.assertEqual(cliente_revisor.get(previa).status_code, 404)
        self.assertEqual(cliente_revisor.get(anexo).status_code, 404)
        self.assertEqual(cliente_revisor.post(detalhe, {"acao": "decidir", "estado": "aceita"}).status_code, 403)
        dados = {"acao": "versao_cega", "original": str(midia.pk), "revisado": "on",
                 "arquivo": SimpleUploadedFile("copia.docx", copia.read_bytes())}
        self.assertRedirects(self.client.post(detalhe, dados), detalhe)
        self.assertContains(cliente_revisor.get(previa), "Texto disponível para o parecer.")
        self.assertNotContains(cliente_revisor.get(previa), proposta.titulo)
        self.assertEqual(cliente_revisor.get(anexo).status_code, 404)

    def test_fluxo_fica_inativo_por_padrao(self):
        with override_settings(OWNPAPER_SUBMISSOES_ATIVAS=False):
            self.assertEqual(self.client.get(reverse("editorial:submissao_enviar")).status_code, 404)
            self.assertEqual(self.client.post(reverse("editorial:submissao_enviar"), {}).status_code, 404)

    def test_limites_de_imagens_por_arquivo_e_por_proposta(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from .submissoes import EnvioForm

        imagem = SimpleUploadedFile("capa.png", b"x" * (10 * 1024 * 1024))
        outra = SimpleUploadedFile("figura.png", b"x" * (5 * 1024 * 1024))
        campo = EnvioForm.base_fields["imagens"]
        self.assertEqual(campo.clean([imagem, outra]), [imagem, outra])
        imagem.size += 1
        with self.assertRaisesMessage(ValidationError, "Cada imagem deve ter até 10 MB."):
            campo.clean([imagem])
        imagem.size -= 1
        outra.size += 1
        with self.assertRaisesMessage(ValidationError, "O conjunto de imagens deve ter até 15 MB."):
            campo.clean([imagem, outra])

    @override_settings(
        OWNPAPER_SUBMISSOES_ATIVAS=True, PUBLIC_BASE_URL="https://revista.example.test",
        OWNPAPER_TURNSTILE_SITE_KEY="chave-publica", OWNPAPER_TURNSTILE_SECRET_KEY="chave-privada",
    )
    def test_limites_de_texto_e_protecao_da_complementacao(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from .documentos_editaveis import MIMES
        from .leitores import SESSAO_LEITOR
        from .models import ArquivoMidia, Leitor, Submissao

        titular = Leitor.objects.create(email="proposta@example.test", nome="Autora", email_verificado_em=timezone.now())
        sessao = self.client.session
        sessao[SESSAO_LEITOR] = {"pk": titular.pk, "fim": int(timezone.now().timestamp()) + 1200}
        sessao.save()

        envio = self.client.post(reverse("editorial:submissao_enviar"), {
            "titulo": "Proposta", "resumo": "a" * 4001, "mensagem": "b" * 4001, "consentimento": "on",
            "arquivo": SimpleUploadedFile("proposta.docx", b"manuscrito"),
        })
        for campo in ("resumo", "mensagem"):
            self.assertEqual(envio.context["form"].errors.as_data()[campo][0].code, "max_length")
        self.assertFalse(Submissao.objects.exists())

        midia = ArquivoMidia.objects.create(
            titulo="Manuscrito", nome_arquivo="proposta.docx", tipo="documento",
            content_type=MIMES["docx"], tamanho=10, confidencial=True,
        )
        proposta = Submissao.objects.create(leitor=titular, arquivo=midia, titulo="Proposta", estado=Submissao.Estado.AJUSTES)
        url = reverse("editorial:submissao_complementar", args=[proposta.token])
        self.assertContains(self.client.get(url), 'data-action="submissao_complemento"')
        invalida = self.client.post(url, {"mini_bio": "a" * 4001})
        self.assertEqual(invalida.context["form"].errors.as_data()["mini_bio"][0].code, "max_length")

        self.assertContains(self.client.post(url, {"mini_bio": "Revisão"}), "Conclua a verificação de segurança")
        proposta.refresh_from_db()
        self.assertEqual(proposta.mini_bio, "")
        with patch("editorial.turnstile.urlopen") as consulta:
            resposta = consulta.return_value.__enter__.return_value
            resposta.read.return_value = json.dumps({
                "success": True, "hostname": "revista.example.test", "action": "submissao_complemento",
            }).encode()
            with patch("editorial.limites.timezone.now", return_value=timezone.now()):
                for indice in range(5):
                    dados = {"mini_bio": f"Revisão {indice}", "cf-turnstile-response": f"teste-{indice}"}
                    self.assertRedirects(self.client.post(url, dados), "/")
                recusada = self.client.post(url, {"mini_bio": "Excedente", "cf-turnstile-response": "teste-excedente"})
                self.assertContains(recusada, "Aguarde antes de atualizar a proposta novamente.")
        proposta.refresh_from_db()
        self.assertEqual(proposta.mini_bio, "Revisão 4")

    @override_settings(OWNPAPER_SUBMISSOES_ATIVAS=True, OWNPAPER_SUBMISSOES_ORCID_OBRIGATORIO=False)
    def test_so_admin_pode_exigir_orcid_no_painel(self):
        from .leitores import SESSAO_LEITOR
        from .models import ConfiguracaoSite, Leitor

        admin = User.objects.create_superuser("admin-envios", "admin-envios@example.test", password=SENHA)
        revisor = User.objects.create_user("revisor-envios", is_staff=True)
        revisor.groups.add(Group.objects.create(name=GRUPO_REVISOR))
        revisor_client = Client()
        entrar_verificado(revisor_client, revisor)
        painel = reverse("editorial:config_submissoes")
        fila = reverse("editorial:submissoes_painel")
        self.assertNotContains(revisor_client.get(fila), painel)
        self.assertEqual(revisor_client.get(painel).status_code, 403)
        self.assertEqual(revisor_client.post(painel, {"orcid_obrigatorio": "on"}).status_code, 403)

        titular = Leitor.objects.create(email="exigencia@example.test", nome="Autora", email_verificado_em=timezone.now(),
                                       orcid="0000-0002-1825-0097")
        leitor = Client()
        sessao = leitor.session
        sessao[SESSAO_LEITOR] = {"pk": titular.pk, "fim": int(timezone.now().timestamp()) + 1200}
        sessao.save()
        url = reverse("editorial:submissao_enviar")
        self.assertFalse(leitor.get(url).context["form"].fields["orcid"].required)
        self.assertContains(leitor.get(url), "Reúna as referências no final")
        self.assertContains(leitor.get(url), "[Inserir Figura 1 aqui]")
        self.assertContains(leitor.get(url), "praca-central-ao-entardecer.jpg")
        ConfiguracaoSite.objects.update_or_create(
            pk=1, defaults={"paginas_funcionais": {"contato": {"introducao": "Fale com a revista."}}},
        )
        entrar_verificado(self.client, admin)
        self.assertContains(self.client.get(fila), f'href="{painel}"')
        self.assertNotContains(self.client.get(fila), "Exigir ORCID em novas propostas")
        self.assertContains(self.client.get(reverse("editorial:configuracao")), f'href="{painel}"')
        self.assertContains(self.client.get(painel), "Exigir ORCID em novas propostas")
        self.assertContains(self.client.get(painel), "Orientações para preparar o manuscrito")
        orientacoes = "Envie um resumo.\n\nUse <Referências> como título."
        self.assertRedirects(self.client.post(painel, {"orcid_obrigatorio": "on", "orientacoes": orientacoes}), painel)
        texto = leitor.get(url)
        self.assertContains(texto, "Envie um resumo.")
        self.assertContains(texto, "Use &lt;Referências&gt; como título.")
        self.assertEqual(ConfiguracaoSite.objects.get().paginas_funcionais["contato"]["introducao"], "Fale com a revista.")
        form = leitor.get(url).context["form"]
        self.assertTrue(form.fields["orcid"].required)
        self.assertTrue(form.fields["orcid"].disabled)
        self.assertEqual(form.initial["orcid"], titular.orcid)
        Leitor.objects.filter(pk=titular.pk).update(orcid="")
        self.assertContains(leitor.post(url, {"titulo": "Sem ORCID", "orcid": titular.orcid}), "Vincule seu ORCID em Meu perfil")
        self.assertRedirects(self.client.post(painel, {}), painel)
        self.assertFalse(leitor.get(url).context["form"].fields["orcid"].required)
        self.assertContains(leitor.post(url, {"titulo": "ORCID inválido", "orcid": "0000-0002-1825-0090"}), "Informe um ORCID válido.")
        self.assertContains(leitor.get(url), "Envie um resumo.")
        self.assertRedirects(self.client.post(painel, {"orientacoes": ""}), painel)
        self.assertNotContains(leitor.get(url), "Como preparar o manuscrito")

    @override_settings(OWNPAPER_SUBMISSOES_ATIVAS=True, OWNPAPER_SUBMISSOES_ORCID_OBRIGATORIO=True)
    def test_manuscrito_privado_revisao_por_email_e_conversao_em_rascunho(self):
        from io import BytesIO
        from pathlib import Path
        from shutil import which
        from subprocess import run
        from tempfile import TemporaryDirectory
        from zipfile import ZipFile

        from django.core import mail
        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image
        from pypdf import PdfReader

        from .documentos_editaveis import MIMES
        from .envios import processar_fila
        from .leitores import SESSAO_LEITOR
        from .models import ArquivoSubmissao, Coautoria, CoautoriaSubmissao, ConfiguracaoSite, Leitor, Submissao, VersaoPublicacao
        from .permissoes import GRUPO_EDITOR_EXTERNO
        from .publicacao import publicar

        if not which("pandoc"):
            self.skipTest("A preparação de manuscritos requer Pandoc.")
        pasta = TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.enterContext(override_settings(OWNPAPER_NATIVE_MEDIA_ROOT=pasta.name, EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"))
        caminho = Path(pasta.name)
        (caminho / "teste.md").write_text("---\nauthor: Metadado privado\n---\n\n## Seção\n\nProposta de estudo.\n")
        for formato in MIMES:
            run(["pandoc", "teste.md", "-o", f"teste.{formato}"], cwd=pasta.name, check=True, timeout=15)
        docx = (caminho / "teste.docx").read_bytes()
        odt = (caminho / "teste.odt").read_bytes()
        arquivo_imagem = BytesIO()
        Image.new("RGB", (32, 18), "white").save(arquivo_imagem, format="PNG")
        foto = arquivo_imagem.getvalue()
        (caminho / "foto.png").write_bytes(foto)
        (caminho / "com-imagem.md").write_text("Texto da proposta.\n\n![Capa](foto.png)\n")
        run(["pandoc", "com-imagem.md", "-o", "com-imagem.docx"], cwd=pasta.name, check=True, timeout=15)

        titular = Leitor.objects.create(email="autor@example.test", nome="Autora convidada", email_verificado_em=timezone.now(),
                                        orcid="0000-0002-1825-0097")
        coautora = Leitor.objects.create(email="coautora@example.test", nome="Coautora convidada", nome_usuario="coautora",
                                        email_verificado_em=timezone.now(), orcid="0000-0001-5109-3700")
        leitor = Client()
        sessao = leitor.session
        sessao[SESSAO_LEITOR] = {"pk": titular.pk, "fim": int(timezone.now().timestamp()) + 1200}
        sessao.save()

        admin = User.objects.create_superuser("triagem", "triagem@example.test", password=SENHA)
        entrar_verificado(self.client, admin)
        painel = reverse("editorial:config_submissoes")
        self.assertRedirects(self.client.post(painel, {
            "orcid_obrigatorio": "on", "agradecimento": "A revista <Teste> agradece o envio.",
            "canal_resposta": "Pelo e-mail da conta", "prazo_resposta": "Em 7 dias úteis",
        }), painel)
        url = reverse("editorial:submissao_enviar")
        busca_coautores = reverse("editorial:submissao_buscar_coautores")
        self.assertEqual(Client().get(url).status_code, 302)
        self.assertEqual(Client().get(busca_coautores, {"q": "coautora"}).status_code, 403)
        self.assertEqual(leitor.get(busca_coautores, {"q": "@coaut"}).json(), {"contas": ["coautora"]})
        self.assertEqual(leitor.get(busca_coautores, {"q": "@AUTO"}).json(), {"contas": ["coautora"]})
        self.assertEqual(leitor.get(busca_coautores, {"q": coautora.orcid}).json(), {"contas": []})
        self.assertEqual(leitor.get(busca_coautores, {"q": "5109-37"}).json(), {"contas": []})
        Leitor.objects.filter(pk=coautora.pk).update(orcid_busca_coautoria=True)
        self.assertEqual(leitor.get(busca_coautores, {"q": "https://orcid.org/" + coautora.orcid}).json(), {"contas": ["coautora"]})
        self.assertEqual(leitor.get(busca_coautores, {"q": "5109-37"}).json(), {"contas": ["coautora"]})
        self.assertEqual(leitor.get(busca_coautores, {"q": "510937"}).json(), {"contas": ["coautora"]})
        self.assertEqual(leitor.get(busca_coautores, {"q": "5109"}).json(), {"contas": []})
        dados = {"titulo": "Proposta de estudo", "resumo": "Resumo inicial", "orcid": "0000-0002-1825-0097",
                 "consentimento": "on", "coautores": "@Coautora"}
        com_imagem = SimpleUploadedFile("com-imagem.docx", (caminho / "com-imagem.docx").read_bytes())
        self.assertContains(leitor.post(url, {**dados, "arquivo": com_imagem}), "separadas do manuscrito")
        self.assertNotContains(leitor.get(url), "Proposta recebida")
        self.assertContains(leitor.get(url), "1600 × 900 px")
        self.assertNotContains(leitor.get(url), 'name="exibir_orcid"')
        self.assertNotContains(leitor.get(url), "Baixar modelo")
        self.assertEqual(leitor.post(url, {**dados, "arquivo": SimpleUploadedFile("proposta.docx", docx),
                                         "imagens": [SimpleUploadedFile("capa.png", foto), SimpleUploadedFile("outra.png", foto)]}).status_code, 302)
        recebida = leitor.get(url)
        for texto in ("Proposta recebida", "A revista &lt;Teste&gt; agradece o envio.", "Pelo e-mail da conta", "Em 7 dias úteis"):
            self.assertContains(recebida, texto)
        self.assertNotContains(recebida, 'name="arquivo"')
        self.assertContains(leitor.get(url), 'name="arquivo"')
        item = Submissao.objects.get()
        convite = CoautoriaSubmissao.objects.get(submissao=item)
        self.assertEqual(convite.leitor, coautora)
        self.assertEqual(convite.orcid, coautora.orcid)
        self.assertEqual(convite.estado, Coautoria.Estado.PENDENTE)
        convites = reverse("editorial:coautorias_leitor")
        resposta = {"convite": convite.pk, "decisao": Coautoria.Estado.CONFIRMADA}
        self.assertEqual(leitor.post(convites, resposta).status_code, 404)
        cliente_coautora = Client()
        sessao_coautora = cliente_coautora.session
        sessao_coautora[SESSAO_LEITOR] = {"pk": coautora.pk, "fim": int(timezone.now().timestamp()) + 1200}
        sessao_coautora.save()
        self.assertContains(cliente_coautora.get(convites), item.titulo)
        self.assertTrue(item.arquivo.confidencial)
        self.assertTrue(item.orcid_publicacao_obrigatorio)
        ConfiguracaoSite.objects.update(submissoes_orcid_obrigatorio=False)
        link_ficha = reverse("editorial:submissao_complementar", args=[item.token])
        link_ficha_autoria = reverse("editorial:ficha_autor_leitor", args=[item.token])
        acompanhamento = leitor.get(link_ficha)
        self.assertContains(acompanhamento, item.titulo)
        self.assertNotContains(acompanhamento, "Salvar informações da proposta")
        self.assertEqual(cliente_coautora.get(link_ficha).status_code, 404)

        link_pdf = reverse("editorial:submissao_pdf", args=[item.pk])
        self.assertEqual(leitor.get(link_pdf).status_code, 302)
        original = self.client.get(link_pdf)
        self.assertEqual(original.headers["Content-Type"], MIMES["docx"])
        self.assertTrue(original.headers["Content-Disposition"].startswith("attachment;"))
        with ZipFile(BytesIO(b"".join(original.streaming_content))) as copia:
            self.assertIn(b"Proposta de estudo", copia.read("word/document.xml"))
            self.assertFalse(any(b"Metadado privado" in copia.read(nome) for nome in copia.namelist() if nome.endswith(".xml")))
        previa_original = reverse("editorial:submissao_previa", args=[item.pk])
        self.assertEqual(leitor.get(previa_original).status_code, 302)
        previa = self.client.get(previa_original)
        self.assertContains(previa, "<p>Proposta de estudo.</p>")
        self.assertIn("no-store", previa.headers["Cache-Control"])
        self.assertNotIn("Content-Disposition", previa.headers)
        imagem_original = item.arquivos_adicionais.get(tipo=ArquivoSubmissao.Tipo.IMAGEM, arquivo__titulo="capa").arquivo
        imagem_descartada = item.arquivos_adicionais.get(tipo=ArquivoSubmissao.Tipo.IMAGEM, arquivo__titulo="outra").arquivo
        self.assertTrue(imagem_original.confidencial)
        previa_imagem = reverse("editorial:submissao_arquivo_previa", args=[item.pk, imagem_original.pk])
        self.assertContains(self.client.get(previa_imagem), f'src="{previa_imagem}?imagem=compacta"')
        compacta = self.client.get(previa_imagem, {"imagem": "compacta"})
        self.assertEqual(compacta.headers["Content-Type"], "image/webp")
        self.assertEqual(Image.open(BytesIO(compacta.content)).size, (32, 18))
        self.assertEqual(leitor.get(previa_imagem, {"imagem": "compacta"}).status_code, 302)
        imagem_protegida = self.client.get(previa_imagem, {"imagem": 1})
        self.assertEqual(imagem_protegida.headers["Content-Type"], "image/png")
        self.assertTrue(imagem_protegida.headers["Content-Disposition"].startswith("inline;"))
        self.assertTrue(b"".join(imagem_protegida.streaming_content).startswith(b"\x89PNG"))
        self.assertEqual(leitor.get(previa_imagem, {"imagem": 1}).status_code, 302)
        self.assertEqual(Client().get(reverse("editorial:midia_publica", args=[imagem_original.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("editorial:midia_visualizar", args=[item.arquivo_id])).status_code, 404)
        detalhe = reverse("editorial:submissao_detalhe", args=[item.pk])
        for midia, uso in ((imagem_original, "usar"), (imagem_descartada, "recusar")):
            self.assertEqual(self.client.post(detalhe, {"acao": "imagem", "arquivo": midia.pk, "uso": uso}).status_code, 302)
            midia.refresh_from_db()
            self.assertEqual(midia.situacao, "pendente")
        decisao = {"acao": "decidir", "estado": "ajustes", "observacao": "Revise o resumo."}
        self.assertContains(self.client.post(detalhe, {**decisao, "observacao": ""}), "Registre o motivo da decisão.")
        self.assertContains(self.client.post(detalhe, {**decisao, "versao": "antiga"}), "A proposta mudou.")
        self.assertEqual(self.client.post(previa_original, decisao).status_code, 405)
        self.assertRedirects(self.client.post(detalhe, {**decisao, "arquivo_revisao": SimpleUploadedFile("revisao.odt", odt)}), detalhe)
        revisao = ArquivoSubmissao.objects.get(tipo=ArquivoSubmissao.Tipo.REVISAO)
        self.assertTrue(revisao.arquivo.confidencial)
        previa_revisao = reverse("editorial:submissao_arquivo_previa", args=[item.pk, revisao.arquivo_id])
        self.assertContains(self.client.get(previa_revisao), "<p>Proposta de estudo.</p>")
        self.assertEqual(processar_fila(), 1)
        self.assertEqual(mail.outbox[0].to, [titular.email])
        self.assertEqual(mail.outbox[0].attachments[0], ("revisao-editorial.odt", odt, MIMES["odt"]))
        arquivo_autor = reverse("editorial:submissao_arquivo_autor", args=[item.token, revisao.arquivo_id])
        self.assertEqual(Client().get(arquivo_autor).status_code, 302)
        self.assertEqual(b"".join(leitor.get(arquivo_autor).streaming_content), odt)
        self.assertRedirects(leitor.post(link_ficha, {"arquivo_final": SimpleUploadedFile("versao-final.odt", odt)}), "/")
        self.assertTrue(ArquivoSubmissao.objects.filter(submissao=item, tipo=ArquivoSubmissao.Tipo.AUTOR).exists())
        self.assertEqual(self.client.post(detalhe, {"acao": "decidir", "estado": "aceita"}).status_code, 302)
        self.assertNotContains(leitor.get(link_ficha), 'name="texto_final"')
        self.assertEqual(leitor.post(link_ficha, {"nome_publico": "Nome público"}).status_code, 302)
        self.assertEqual(leitor.get(link_ficha_autoria).status_code, 404)
        editora = User.objects.create_user("editora-externa", is_staff=True)
        editora.groups.add(Group.objects.create(name=GRUPO_EDITOR_EXTERNO))
        cliente_editora = Client()
        entrar_verificado(cliente_editora, editora)
        self.assertEqual(cliente_editora.post(detalhe, {"acao": "decidir", "estado": "rejeitada"}).status_code, 403)
        liberacao = {"acao": "ficha_autoria", "ficha_liberada": "on"}
        self.assertEqual(cliente_editora.post(detalhe, liberacao).status_code, 403)
        self.assertRedirects(self.client.post(detalhe, liberacao), detalhe)
        self.assertEqual(Client().get(link_ficha_autoria).status_code, 302)
        self.assertContains(leitor.get(link_ficha_autoria), "Minha ficha de autor")
        self.assertContains(cliente_editora.post(detalhe, {"acao": "converter"}), "Aguarde a confirmação dos coautores")
        self.assertRedirects(cliente_coautora.post(convites, resposta), convites)
        self.assertRedirects(self.client.post(detalhe, {**liberacao, "coautor": convite.pk}), detalhe)
        self.assertContains(cliente_coautora.get(link_ficha_autoria), "Minha ficha de autor")
        self.assertEqual(cliente_editora.post(detalhe, {"acao": "converter"}).status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.estado, "convertida")
        self.assertIsNone(item.publicacao.versao_publica_id)
        self.assertEqual(item.publicacao.versao_atual.autor.leitor_id, titular.pk)
        self.assertEqual([autor.leitor_id for autor in item.publicacao.versao_atual.assinaturas], [titular.pk, coautora.pk])
        self.assertEqual(item.publicacao.versao_atual.corpo, "")
        with self.assertRaisesMessage(ValidationError, "Preencha o texto da matéria"):
            publicar(admin, item.publicacao_id, item.publicacao.versao_atual_id)
        imagem = item.publicacao.versao_atual.anexos.get()
        self.assertNotEqual(imagem.pk, imagem_original.pk)
        self.assertFalse(imagem.confidencial)
        self.assertEqual(imagem.situacao, "pendente")
        self.assertEqual(Client().get(reverse("editorial:midia_publica", args=[imagem.pk])).status_code, 404)
        editar = reverse("editorial:editar_publicacao", args=[item.publicacao.pk])
        self.assertContains(cliente_editora.get(editar), "Arquivos da proposta")
        versao = item.publicacao.versao_atual
        self.assertEqual(cliente_editora.post(editar, {
            "titulo": "Título editorial", "corpo": "<p>Texto &lt;original&gt;</p>", "versao": versao.pk,
            "autor": versao.autor_id, "anexos": [imagem.pk],
        }).status_code, 302)
        item.publicacao.refresh_from_db()
        self.assertIn("&lt;original&gt;", item.publicacao.versao_atual.corpo)
        self.assertEqual(Client().get(item.publicacao.get_absolute_url()).status_code, 404)
        pub = item.publicacao
        autor = pub.versao_atual.autor
        versao = pub.versao_atual
        versao.coautorias.filter(autor=autor).delete()
        VersaoPublicacao.objects.filter(pk=versao.pk).update(autor=None)
        with self.assertRaisesMessage(ValidationError, "Inclua na autoria a pessoa que enviou a proposta com ORCID obrigatório."):
            publicar(admin, pub.pk, versao.pk)
        VersaoPublicacao.objects.filter(pk=versao.pk).update(autor=autor)
        publicar(admin, pub.pk, versao.pk)
        visitante = Client()
        rota_imagem = reverse("editorial:midia_publica", args=[imagem.pk])
        self.assertEqual(visitante.get(rota_imagem).status_code, 404)
        detalhe_midia = reverse("editorial:midia_detalhe", args=[imagem.pk])
        self.assertEqual(self.client.post(detalhe_midia, {"acao": "aprovar"}).status_code, 302)
        self.assertEqual(visitante.get(rota_imagem).status_code, 200)
        self.assertEqual(autor.orcid, item.orcid)
        materia = visitante.get(pub.get_absolute_url())
        self.assertContains(materia, item.orcid)
        self.assertContains(materia, coautora.orcid)
        self.assertContains(materia, "Nome público")
        self.assertContains(materia, "Coautora convidada")
        self.assertNotContains(materia, f'href="{autor.get_absolute_url()}"')
        self.assertEqual(visitante.get(autor.get_absolute_url()).status_code, 404)

        self.assertRedirects(leitor.post(link_ficha_autoria, {
            "nome_exibicao": "Nome público", "mini_bio": "Biografia da autora.", "identificacao_publica": "nome",
            "instagram": "https://www.instagram.com/exemplo/", "foto": SimpleUploadedFile("perfil.png", foto),
        }), link_ficha_autoria)
        autor.refresh_from_db()
        foto_publica = reverse("editorial:midia_publica", args=[autor.foto_id])
        self.assertEqual(visitante.get(foto_publica).status_code, 200)
        self.assertContains(visitante.get(autor.get_absolute_url()), "Biografia da autora.")
        self.assertContains(visitante.get(reverse("editorial:autores")), f'href="{autor.get_absolute_url()}"')
        self.assertContains(visitante.get(pub.get_absolute_url()), f'href="{autor.get_absolute_url()}"')
        self.assertNotContains(visitante.get(autor.get_absolute_url()), item.orcid)
        pdf = visitante.get(reverse("editorial:publicacao_pdf", args=[pub.pk]))
        texto_pdf = PdfReader(BytesIO(pdf.content)).pages[0].extract_text()
        self.assertIn(item.orcid, texto_pdf)
        self.assertIn(coautora.orcid, texto_pdf)
        csv = visitante.get(reverse("editorial:busca"), {"export": "csv_all"})
        self.assertIn(item.orcid.encode(), b"".join(csv.streaming_content))
        self.assertContains(visitante.get(reverse("editorial:busca"), {"q": item.orcid}), pub.get_absolute_url())
        self.assertContains(visitante.get(reverse("editorial:busca"), {"q": coautora.orcid}), pub.get_absolute_url())
        perfil = reverse("editorial:perfil_leitor")
        dados = {"nome": titular.nome, "nome_usuario": "autoraconvidada"}
        self.assertRedirects(leitor.post(perfil, {**dados, "exibir_orcid": "on"}), "/")
        self.assertContains(visitante.get(autor.get_absolute_url()), item.orcid)
        self.assertRedirects(leitor.post(perfil, dados), "/")
        self.assertNotContains(visitante.get(autor.get_absolute_url()), item.orcid)
        self.assertRedirects(self.client.post(detalhe, {"acao": "ficha_autoria"}), detalhe)
        self.assertEqual(leitor.get(link_ficha_autoria).status_code, 404)
        self.assertEqual(visitante.get(autor.get_absolute_url()).status_code, 404)
        self.assertEqual(visitante.get(foto_publica).status_code, 404)
        self.assertContains(visitante.get(pub.get_absolute_url()), item.orcid)

    @override_settings(OWNPAPER_SUBMISSOES_ATIVAS=True)
    def test_sorteio_automatico_e_manual_excluem_autoria_e_contas_repetidas(self):
        from pathlib import Path
        from shutil import which
        from tempfile import TemporaryDirectory

        from django.core.files.uploadedfile import SimpleUploadedFile

        from .leitores import SESSAO_LEITOR
        from .models import ConfiguracaoSite, Leitor, Submissao

        if not which("pandoc"):
            self.skipTest("O envio de manuscritos requer Pandoc.")
        pasta = TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.enterContext(override_settings(OWNPAPER_NATIVE_MEDIA_ROOT=pasta.name))
        config, _ = ConfiguracaoSite.objects.update_or_create(pk=1, defaults={
            "submissoes_pares": ConfiguracaoSite.Pares.AUTOMATICO, "submissoes_orcid_obrigatorio": True,
        })
        titular = Leitor.objects.create(email="autor-sorteio@example.test", nome="Autora", orcid="0000-0002-1825-0097",
                                        email_verificado_em=timezone.now())
        coautor = Leitor.objects.create(email="no-orcid@example.test", nome="Coautor", nome_usuario="pendente-orcid",
                                        email_verificado_em=timezone.now())
        leitor = Client()
        sessao = leitor.session
        sessao[SESSAO_LEITOR] = {"pk": titular.pk, "fim": int(timezone.now().timestamp()) + 600}
        sessao.save()
        equipe = Group.objects.create(name=GRUPO_REVISOR)
        admin = User.objects.create_superuser("admin-sorteio", titular.email)
        entrar_verificado(self.client, admin)
        documento = Path(__file__).with_name("manuscritos").joinpath("modelo-manuscrito.docx").read_bytes()

        def enviar(coautores=""):
            return leitor.post(reverse("editorial:submissao_enviar"), {
                "titulo": "Estudo para avaliação", "consentimento": "on", "coautores": coautores,
                "arquivo": SimpleUploadedFile("estudo.docx", documento),
            })

        self.assertContains(enviar(coautor.nome_usuario), "Todos os coautores precisam vincular o ORCID")
        self.assertFalse(Submissao.objects.exists())
        primeiro = User.objects.create_user("primeiro-sorteio", "primeiro@example.test", is_staff=True)
        primeiro.groups.add(equipe)
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create_user("endereco-repetido", "PRIMEIRO@example.test", is_staff=True)
        self.assertEqual(enviar().status_code, 302)
        item = Submissao.objects.get()
        detalhe = reverse("editorial:submissao_detalhe", args=[item.pk])
        self.assertTrue(item.revisao_pares_automatica)
        self.assertFalse(item.rodadas_revisao.exists())
        self.assertContains(self.client.get(detalhe), "Aguardando dois revisores aptos")
        self.assertEqual(self.client.post(detalhe, {"acao": "decidir", "estado": "aceita"}).status_code, 403)

        segundo = User.objects.create_user("segundo-sorteio", "segundo@example.test", is_staff=True)
        segundo.groups.add(equipe)
        self.assertRedirects(self.client.post(detalhe, {"acao": "sortear_pares"}), detalhe)
        sorteados = set(item.rodadas_revisao.get().pareceres.values_list("revisor_id", flat=True))
        self.assertIn(segundo.pk, sorteados)
        self.assertIn(primeiro.pk, sorteados)

        outra = Leitor.objects.create(email="outra-sorteio@example.test", nome="Outra pessoa", orcid="0000-0001-5109-3700",
                                      email_verificado_em=timezone.now())
        sessao = leitor.session
        sessao[SESSAO_LEITOR] = {"pk": outra.pk, "fim": int(timezone.now().timestamp()) + 600}
        sessao.save()
        self.assertEqual(enviar().status_code, 302)
        nova = Submissao.objects.get(leitor=outra)
        self.assertEqual(nova.estado, Submissao.Estado.TRIAGEM)
        self.assertEqual(nova.rodadas_revisao.get().pareceres.count(), 2)
        painel = reverse("editorial:config_submissoes")
        self.assertRedirects(self.client.post(painel, {"modo_pares": "sorteio", "orcid_obrigatorio": "on"}), painel)
        config.refresh_from_db()
        self.assertEqual(config.submissoes_pares, ConfiguracaoSite.Pares.SORTEIO)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_revisao_por_pares_compartilha_ajustes_e_exige_dois_aceites(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from django.core import mail
        from django.core.files.uploadedfile import SimpleUploadedFile

        from .documentos_editaveis import MIMES
        from .envios import processar_fila
        from .leitores import SESSAO_LEITOR
        from .models import ArquivoMidia, ArquivoSubmissao, EmailFila, Leitor, Submissao

        pasta = TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.enterContext(override_settings(OWNPAPER_NATIVE_MEDIA_ROOT=pasta.name))
        documento = Path(__file__).with_name("manuscritos").joinpath("modelo-manuscrito.docx").read_bytes()
        titular = Leitor.objects.create(email="autora-pares@example.test", nome="Autora", email_verificado_em=timezone.now())
        leitor = Client()
        sessao = leitor.session
        sessao[SESSAO_LEITOR] = {"pk": titular.pk, "fim": int(timezone.now().timestamp()) + 1200}
        sessao.save()
        equipe = Group.objects.create(name=GRUPO_REVISOR)
        revisores = [User.objects.create_user(nome, f"{nome}@example.test", is_staff=True) for nome in ("primeiro", "segundo", "outro")]
        clientes = [Client() for _ in revisores]
        for revisor, cliente in zip(revisores, clientes):
            revisor.groups.add(equipe)
            entrar_verificado(cliente, revisor)
        primeiro, segundo, externo = clientes
        admin = User.objects.create_superuser("admin-pares", "admin-pares@example.test", password=SENHA)
        entrar_verificado(self.client, admin)

        def abrir_proposta(nome):
            midia = ArquivoMidia.objects.create(titulo=nome, nome_arquivo=f"{nome}.docx", tamanho=1,
                                                tipo="documento", content_type=MIMES["docx"], confidencial=True)
            proposta = Submissao.objects.create(titulo=nome, arquivo=midia, leitor=titular)
            detalhe = reverse("editorial:submissao_detalhe", args=[proposta.pk])
            self.assertRedirects(self.client.post(detalhe, {
                "acao": "atribuir_pares", "primeiro": revisores[0].pk, "segundo": revisores[1].pk,
            }), detalhe)
            return proposta, detalhe, proposta.rodadas_revisao.get()

        proposta, detalhe, rodada = abrir_proposta("Discordância editorial")
        def registrar(cliente, resultado, observacao="", arquivo=None):
            dados = {"acao": "parecer", "rodada": rodada.pk, "estado": resultado, "observacao": observacao}
            if arquivo:
                dados["arquivo_revisao"] = SimpleUploadedFile("anotacoes.docx", arquivo)
            return cliente.post(detalhe, dados)

        self.assertEqual(self.client.post(detalhe, {"acao": "decidir", "estado": "aceita"}).status_code, 403)
        self.assertEqual(registrar(externo, "aceita").status_code, 403)
        self.assertRedirects(registrar(primeiro, "ajustes", "Confira os métodos.", documento), detalhe)
        self.assertFalse(EmailFila.objects.filter(destinatario=titular.email).exists())
        self.assertEqual(EmailFila.objects.get().destinatario, revisores[1].email)
        parecer = rodada.pareceres.get(revisor=revisores[0])
        self.assertContains(segundo.get(detalhe), "Confira os métodos.")
        arquivo_par = reverse("editorial:submissao_arquivo_parecer", args=[proposta.pk, parecer.pk])
        self.assertEqual(b"".join(segundo.get(arquivo_par).streaming_content), documento)
        self.assertEqual(externo.get(arquivo_par).status_code, 403)
        link_autor = reverse("editorial:submissao_arquivo_autor", args=[proposta.token, parecer.arquivo_id])
        self.assertEqual(leitor.get(link_autor).status_code, 404)
        self.assertRedirects(registrar(segundo, "aceita", "Discordo do pedido de ajustes."), detalhe)
        self.assertContains(self.client.get(detalhe), "Responder aos pareceres divergentes")
        self.assertEqual(self.client.post(detalhe, {"acao": "concluir_pares", "rodada": rodada.pk, "estado": "aceita"}).status_code, 200)
        self.assertFalse(EmailFila.objects.filter(destinatario=titular.email).exists())
        self.assertRedirects(registrar(primeiro, "aceita"), detalhe)
        proposta.refresh_from_db()
        self.assertEqual(proposta.estado, "aceita")
        self.assertEqual(EmailFila.objects.filter(destinatario=titular.email).count(), 1)
        self.assertEqual(registrar(segundo, "aceita").status_code, 403)

        proposta, detalhe, rodada = abrir_proposta("Ajustes editoriais")
        self.assertRedirects(registrar(primeiro, "ajustes", "Reveja o resumo.", documento), detalhe)
        self.assertRedirects(registrar(segundo, "ajustes", "Reveja a conclusão.", documento), detalhe)
        proposta.refresh_from_db()
        self.assertEqual(proposta.estado, "ajustes")
        devolucao = EmailFila.objects.filter(destinatario=titular.email).latest("pk")
        self.assertEqual(devolucao.arquivos_submissao.count(), 2)
        self.assertIn("Reveja o resumo.", devolucao.texto)
        self.assertIn("Reveja a conclusão.", devolucao.texto)
        self.assertEqual(processar_fila(), 5)
        mensagem = next(item for item in mail.outbox if len(item.attachments) == 2)
        self.assertEqual([item.filename for item in mensagem.attachments], ["revisao-editorial-1.docx", "revisao-editorial-2.docx"])
        nova_versao = ArquivoMidia.objects.create(titulo="Nova versão", nome_arquivo="nova-versao.docx", tamanho=1,
                                                 tipo="documento", content_type=MIMES["docx"], confidencial=True)
        ArquivoSubmissao.objects.create(submissao=proposta, arquivo=nova_versao, tipo=ArquivoSubmissao.Tipo.AUTOR)
        self.assertRedirects(self.client.post(detalhe, {
            "acao": "atribuir_pares", "primeiro": revisores[0].pk, "segundo": revisores[1].pk,
        }), detalhe)
        self.assertEqual(proposta.rodadas_revisao.get(encerrada_em__isnull=True).manuscrito, nova_versao)


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False, OWNPAPER_QUIZ_REQUER_LOGIN=False)
class QuizTests(TestCase):
    def test_edicao_aprovada_preserva_vinculos_e_sessao_em_andamento(self):
        from .models import AuditLog, OpcaoQuiz, PerguntaQuiz, RespostaQuiz, VersaoPublicacao

        autor = User.objects.create_user("quiz-autor", password=SENHA, is_staff=True)
        autor.groups.add(Group.objects.create(name=GRUPO_AUTOR))
        revisor = User.objects.create_user("quiz-revisor", password=SENHA, is_staff=True)
        revisor.groups.add(Group.objects.create(name=GRUPO_REVISOR))
        pergunta = PerguntaQuiz.objects.create(
            enunciado="Pergunta original", criada_por=autor, decidida_por=revisor, estado=PerguntaQuiz.Estado.APROVADA,
        )
        OpcaoQuiz.objects.create(pergunta=pergunta, texto="Correta antes da edição", correta=True)
        OpcaoQuiz.objects.create(pergunta=pergunta, texto="Correta depois da edição", ordem=1)
        artigo = Publicacao.objects.create(slug="materia-com-pergunta-editavel")
        versao = VersaoPublicacao.objects.create(publicacao=artigo, titulo="Quiz", quiz_habilitado=True)
        artigo.versao_publica = versao
        artigo.save()
        versao.perguntas.add(pergunta)
        inicio = reverse("editorial:quiz_publicacao", args=[artigo.slug])
        visitante = Client()
        sessao_antiga = visitante.post(inicio).url

        editar = reverse("editorial:quiz_pergunta_editar", args=[pergunta.pk])
        detalhe = reverse("editorial:quiz_pergunta", args=[pergunta.pk])
        entrar_verificado(self.client, autor)
        self.assertNotContains(self.client.get(detalhe), "Editar pergunta")
        self.assertEqual(self.client.post(editar).status_code, 403)
        entrar_verificado(self.client, revisor)
        self.assertContains(self.client.get(detalhe), f'href="{editar}"')
        formulario = self.client.get(editar)
        self.assertContains(formulario, 'value="Correta antes da edição"')
        dados = {
            "enunciado": "Pergunta atualizada", "revisao": formulario.context["form"]["revisao"].value(),
            "opcoes-TOTAL_FORMS": 3, "opcoes-INITIAL_FORMS": 2,
            "opcoes-0-texto": "Correta antes da edição", "opcoes-0-DELETE": "on",
            "opcoes-1-texto": "Correta depois da edição", "opcoes-1-correta": "on",
            "opcoes-2-texto": "Nova incorreta",
        }
        self.assertRedirects(self.client.post(editar, dados), detalhe)
        pergunta.refresh_from_db()
        self.assertEqual(pergunta.estado, PerguntaQuiz.Estado.APROVADA)
        self.assertEqual(pergunta.criada_por, autor)
        self.assertEqual(pergunta.decidida_por, revisor)
        self.assertEqual(list(versao.perguntas.all()), [pergunta])
        self.assertTrue(AuditLog.objects.filter(acao="quiz_pergunta_editada", alvo_id=str(pergunta.pk), usuario=revisor).exists())
        self.assertContains(self.client.post(editar, {**dados, "enunciado": "Conflito"}), "A pergunta mudou")
        self.assertContains(self.client.get(detalhe), "Pergunta atualizada")

        self.assertContains(visitante.get(sessao_antiga), "Pergunta original")
        self.assertEqual(visitante.post(sessao_antiga, {"acao": "responder", "indice": 0, "escolha": 0}).status_code, 302)
        self.assertTrue(RespostaQuiz.objects.get(pergunta=pergunta).correta)
        nova = visitante.get(visitante.post(inicio).url)
        self.assertContains(nova, "Pergunta atualizada")
        self.assertContains(nova, "Nova incorreta")
        self.assertNotContains(nova, "Correta antes da edição")

    def test_visitante_pode_salvar_resultado_e_ranking_conta_a_pergunta_uma_vez(self):
        from .leitores import SESSAO_LEITOR
        from .models import Leitor, OpcaoQuiz, PerguntaQuiz, RespostaQuiz

        pergunta = PerguntaQuiz.objects.create(enunciado="Questão única", estado=PerguntaQuiz.Estado.APROVADA)
        OpcaoQuiz.objects.create(pergunta=pergunta, texto="Correta", correta=True)
        visitante = Client()
        inicio = reverse("editorial:quiz_estudo")
        primeira = visitante.post(inicio, {"quantidade": 5}).url
        self.assertEqual(visitante.post(primeira, {"acao": "responder", "indice": 0, "escolha": "0"}).status_code, 302)
        self.assertContains(visitante.get(primeira), "Entrar para salvar este resultado")
        self.assertEqual(visitante.post(primeira, {"acao": "salvar"}).status_code, 403)
        leitor = Leitor.objects.create(email="ranking@example.test", nome="Leitor", email_verificado_em=timezone.now())
        sessao = visitante.session
        sessao[SESSAO_LEITOR] = {"pk": leitor.pk, "fim": int((timezone.now() + timedelta(hours=1)).timestamp())}
        sessao.save()
        self.assertContains(visitante.get(primeira), "Salvar este resultado")
        self.assertRedirects(visitante.post(primeira, {"acao": "salvar"}), reverse("editorial:quiz_historico"))
        segunda = visitante.post(inicio, {"quantidade": 5}).url
        visitante.post(segunda, {"acao": "responder", "indice": 0, "escolha": "0"})
        self.assertEqual(RespostaQuiz.objects.filter(pergunta=pergunta, sessao__leitor=leitor, correta=True).count(), 2)
        ranking = visitante.get(reverse("editorial:quiz_historico"))
        self.assertEqual(ranking.context["pontos"], 1)
        self.assertEqual(ranking.context["posicao"], 1)
        self.assertEqual(Client().get(primeira).status_code, 404)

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
        def conferir_etapa(indice):
            opcoes = sessao.questoes[indice]["opcoes"]
            tipo = "radio" if sum(opcao["correta"] for opcao in opcoes) == 1 else "checkbox"
            self.assertContains(visitante.get(inicio.url), f'type="{tipo}" name="escolha"', count=len(opcoes))

        conferir_etapa(0)
        opcao_correta = [i for i, opcao in enumerate(sessao.questoes[0]["opcoes"]) if opcao["correta"]]
        self.assertEqual(visitante.post(inicio.url, {"acao": "responder", "indice": 0, "escolha": opcao_correta}).status_code, 302)
        self.assertEqual(visitante.post(inicio.url, {"acao": "pular", "indice": 0}).status_code, 302)
        self.assertEqual(RespostaQuiz.objects.count(), 1)
        conferir_etapa(1)
        self.assertEqual(visitante.post(inicio.url, {"acao": "pular", "indice": 1}).status_code, 302)
        conferir_etapa(2)
        self.assertEqual(visitante.post(inicio.url, {"acao": "finalizar", "indice": 2}).status_code, 302)
        resultado = visitante.get(inicio.url)
        self.assertContains(resultado, "1 acertos, 0 erros e 1 puladas.")
        self.assertEqual(resultado.context["resultado"]["percentual"], 50)

    def test_quiz_incorporado_refaz_respostas_erradas_sem_expor_a_sessao(self):
        from .models import OpcaoQuiz, PerguntaQuiz, SessaoQuiz, VersaoPublicacao

        artigo = Publicacao.objects.create(slug="texto-com-quiz")
        versao = VersaoPublicacao.objects.create(publicacao=artigo, titulo="Quiz", corpo="<p>Texto.</p>", quiz_habilitado=True)
        artigo.versao_atual = artigo.versao_publica = versao
        artigo.save()
        pergunta = PerguntaQuiz.objects.create(enunciado="Qual é a correta?", estado=PerguntaQuiz.Estado.APROVADA)
        OpcaoQuiz.objects.create(pergunta=pergunta, texto="Errada", ordem=0)
        OpcaoQuiz.objects.create(pergunta=pergunta, texto="Certa", correta=True, ordem=1)
        versao.perguntas.add(pergunta)
        inicio = reverse("editorial:quiz_publicacao", args=[artigo.slug]) + "?na_publicacao=1"
        visitante = Client()
        rodada = visitante.post(inicio).url
        self.assertContains(visitante.get(rodada), "data-quiz-etapa")
        self.assertContains(visitante.get(rodada), 'type="radio" name="escolha"', count=2)
        self.assertNotContains(visitante.get(rodada), "<html")
        self.assertEqual(Client().get(rodada).status_code, 404)
        self.assertEqual(visitante.post(rodada, {"acao": "responder", "indice": 0, "escolha": [0, 1]}).url, rodada)
        self.assertContains(visitante.get(rodada), "Selecione apenas uma alternativa.")
        self.assertEqual(SessaoQuiz.objects.get().proxima, 0)
        self.assertEqual(visitante.post(rodada, {"acao": "responder", "indice": 0, "escolha": 0}).url, rodada)
        self.assertContains(visitante.get(rodada), "Refazer erradas")
        nova = visitante.post(rodada, {"acao": "refazer"}).url
        self.assertNotEqual(nova, rodada)
        self.assertContains(visitante.get(nova), "Pergunta 1 de 1")
        self.assertEqual(SessaoQuiz.objects.count(), 2)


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
    def test_cards_da_visao_geral_abrem_publicacoes_com_o_filtro_correspondente(self):
        from .models import VersaoPublicacao

        admin = User.objects.create_superuser("gestora-cards", password=SENHA)
        entrar_verificado(self.client, admin)
        estados = Publicacao.Estado
        destinos = {
            estados.RASCUNHO: "Rascunho de teste",
            estados.EM_REVISAO: "Revisão ainda no ar",
            estados.AGENDADA: "Agendamento de teste",
        }
        for estado, titulo in destinos.items():
            publicacao = Publicacao.objects.create(slug=estado, estado=estado)
            versao = VersaoPublicacao.objects.create(publicacao=publicacao, titulo=titulo)
            Publicacao.objects.filter(pk=publicacao.pk).update(
                versao_atual=versao, versao_publica=versao if estado == estados.EM_REVISAO else None,
            )
        destinos["no_ar"] = destinos[estados.EM_REVISAO]
        inicio = self.client.get(reverse("editorial:painel"))
        lista = reverse("editorial:lista_painel")
        for estado, titulo in destinos.items():
            url = f"{lista}?estado={estado}"
            self.assertContains(inicio, f'href="{url}"')
            self.assertEqual([item.versao_atual.titulo for item in self.client.get(url).context["pagina"]], [titulo])

    @override_settings(OWNPAPER_SITE_NAME="OwnPaper")
    def test_marca_padrao_e_abertura_do_grupo_da_pagina_atual(self):
        from .models import ConfiguracaoSite

        ConfiguracaoSite.objects.filter(pk=1).update(nome_site="Novo projeto")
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
    def test_sugestao_usa_a_paleta_original_e_as_abas_aparecem_em_todas_as_secoes(self):
        from config.color_palette import suggest_primary, suggest_secondary
        from .models import ConfiguracaoSite

        user = User.objects.create_superuser("admin-abas", "abas@example.test", password=SENHA)
        entrar_verificado(self.client, user)
        config, _ = ConfiguracaoSite.objects.update_or_create(pk=1, defaults={"paleta_cor_1": "#773399", "paleta_cor_2": "#1d4ed8"})
        sugestao = reverse("editorial:config_sugerir_cor")
        self.assertEqual(self.client.get(sugestao, {"cor": "#773399"}).json(), {"cor": suggest_secondary("#773399")})
        self.assertEqual(self.client.get(sugestao, {"cor": "#773399", "alvo": "primaria"}).json(), {"cor": suggest_primary("#773399")})
        self.assertEqual(self.client.get(sugestao, {"cor": "cor inválida"}).status_code, 400)
        self.assertEqual(Client().get(sugestao, {"cor": "#773399"}).status_code, 302)
        config.refresh_from_db()
        self.assertEqual(config.paleta_cor_2, "#1d4ed8")
        abas = [reverse("editorial:configuracao"), reverse("editorial:config_home"),
                reverse("editorial:config_lista", args=["menu"]), reverse("editorial:config_lista", args=["redirecionamentos"])]
        for rota in [*abas, reverse("editorial:config_novo", args=["menu"])]:
            resposta = self.client.get(rota)
            self.assertContains(resposta, 'aria-label="Seções das configurações do site"')
            for aba in abas:
                self.assertContains(resposta, f'href="{aba}"')
            self.assertContains(resposta, 'class="button" href="' + (rota if rota in abas else abas[2]) + '" aria-current="page"')

    def test_paleta_original_e_cores_customizadas_somente_no_site_publico(self):
        self.assertContains(self.client.get("/"), "--logo: #1f3b5c")
        user = User.objects.create_superuser("admin-paleta", "paleta@example.test", password=SENHA)
        entrar_verificado(self.client, user)
        url = reverse("editorial:configuracao")
        dados = {"home_quantidade": 5, "paleta_cor_1": "#423782", "paleta_cor_2": "#159268", "tema_padrao_site": "escuro"}
        self.assertContains(self.client.get(url), "Tema e paleta do site público")
        self.assertEqual(self.client.post(url, dados).status_code, 302)
        self.assertContains(self.client.get("/"), "--logo: #423782")
        self.assertContains(self.client.get("/"), 'data-tema-padrao="escuro"')
        self.assertNotContains(self.client.get("/admin/"), "--logo: #423782")
        self.assertContains(self.client.post(url, {**dados, "paleta_cor_1": "#-12345"}), "Informe uma cor no formato")

    def test_carrossel_e_destaques_so_mostram_publicacoes_no_ar(self):
        from .models import ConfiguracaoSite, DestaqueHome, VersaoPublicacao

        config = ConfiguracaoSite.objects.get(pk=1)
        for slug, titulo, tipo, publica in (
            ("primeira", "No carrossel", DestaqueHome.Tipo.CARROSSEL, True),
            ("destaque", "Em destaque", DestaqueHome.Tipo.DESTAQUE, True),
            ("rascunho", "Título confidencial", DestaqueHome.Tipo.CARROSSEL, False),
        ):
            item = Publicacao.objects.create(slug=slug)
            versao = VersaoPublicacao.objects.create(publicacao=item, titulo=titulo, corpo="<p>Conteúdo de exemplo</p>")
            item.versao_atual = versao
            item.versao_publica = versao if publica else None
            item.save()
            DestaqueHome.objects.create(configuracao=config, tipo=tipo, publicacao=item)

        home = self.client.get("/")
        self.assertContains(home, 'data-carrossel')
        self.assertContains(home, "Em destaque", count=1)
        self.assertNotContains(home, "Título confidencial")
        config.home_carrossel = False
        config.save()
        self.assertNotContains(self.client.get("/"), "data-carrossel")

    def test_home_separa_posicoes_e_pagina_por_data_publicada(self):
        from .models import ConfiguracaoSite, DestaqueHome, VersaoPublicacao

        user = User.objects.create_superuser("admin-home", "home@example.test", password=SENHA)
        entrar_verificado(self.client, user)
        configuracao, _ = ConfiguracaoSite.objects.update_or_create(pk=1, defaults={"introducao_home": "Introdução arquivada"})
        itens = []
        for indice, data_editorial in enumerate((date(2022, 1, 1), None, date(2025, 1, 1), None, None)):
            item = Publicacao.objects.create(slug=f"item-home-{indice}", publicada_em=timezone.now() - timedelta(days=indice))
            item.versao_publica = VersaoPublicacao.objects.create(
                publicacao=item, titulo=f"Item da página inicial {indice}", corpo="<p>Texto</p>", data_editorial=data_editorial,
            )
            item.save(update_fields=["versao_publica"])
            itens.append(item)

        url = reverse("editorial:config_home")
        painel = self.client.get(url)
        self.assertContains(painel, 'name="home_quantidade"', count=1)
        self.assertNotContains(painel, 'name="home_itens_por_pagina"')
        self.assertNotContains(self.client.get(reverse("editorial:configuracao")), 'name="home_quantidade"')
        self.assertEqual([(grupo["tipo"], len(grupo["itens"])) for grupo in painel.context["grupos"]],
                         [("carrossel", 3), ("destaque", 2)])

        dados = {"home_carrossel": "on", "home_carrossel_quantidade": 3, "home_carrossel_intervalo": 5,
                 "home_destaques": "on", "home_destaques_quantidade": 2, "home_recentes": "on", "home_quantidade": 2,
                 "carrossel-2-publicacao": itens[2].pk, "destaque-0-publicacao": itens[4].pk}
        duplicada = self.client.post(url, {**dados, "carrossel-0-publicacao": itens[2].pk})
        self.assertContains(duplicada, "Use esta publicação uma única vez nesta seção.")
        self.assertFalse(configuracao.itens_home.exists())
        self.assertRedirects(self.client.post(url, dados), url)
        self.assertEqual(list(configuracao.itens_home.values_list("tipo", "ordem", "publicacao_id")),
                         [(DestaqueHome.Tipo.DESTAQUE, 0, itens[4].pk), (DestaqueHome.Tipo.CARROSSEL, 2, itens[2].pk)])

        inicio = self.client.get("/")
        self.assertNotContains(inicio, "Introdução arquivada")
        self.assertContains(inicio, 'class="brand public-brand-default"')
        self.assertContains(inicio, 'data-carrossel')
        self.assertEqual(list(inicio.context["publicacoes"]), [itens[1], itens[3]])
        seguintes = self.client.get("/", {"page": 2})
        self.assertNotContains(seguintes, 'data-carrossel')
        self.assertEqual(list(seguintes.context["publicacoes"]), [itens[2], itens[0]])

    def test_home_oferece_indexador_e_rodape_so_lista_paginas_publicadas(self):
        from .models import PaginaInstitucional, RegistroIndexador, VersaoInstitucional

        RegistroIndexador.objects.create(slug="referencia", titulo="Referência pública")
        RegistroIndexador.objects.create(slug="oculto", titulo="Referência privada", ativo=False)
        cookies = PaginaInstitucional.objects.create(caminho="cookies")
        cookies.versao_publica = VersaoInstitucional.objects.create(pagina=cookies, titulo="Política de cookies")
        cookies.save(update_fields=["versao_publica"])
        PaginaInstitucional.objects.create(caminho="sobre")

        home = self.client.get("/")
        self.assertContains(home, "1 referência")
        self.assertContains(home, "Pesquisar no indexador")
        self.assertContains(home, 'href="/privacidade/">Privacidade, dados e termos', count=1)
        self.assertContains(home, 'href="/privacidade/#politica-cookies"')
        self.assertNotContains(home, 'href="/sobre/"')

    def test_busca_rapida_abre_a_publica_e_consentimento_preserva_os_termos(self):
        busca = reverse("editorial:busca")
        self.assertContains(self.client.get("/"), f'action="{busca}"')
        avancada = self.client.get(busca, {"avancada": "1"})
        self.assertContains(avancada, 'id="busca-avancada" open="open"')
        self.assertNotContains(avancada, "Nenhuma publicação encontrada.")

        resultado = self.client.get(busca, {"q": "teste rápido"})
        destino = resultado.wsgi_request.get_full_path()
        self.assertContains(resultado, 'type="search" name="q"')
        self.assertContains(resultado, f'name="next" value="{destino}"')
        resposta = self.client.post(reverse("editorial:preferencias_privacidade"), {
            "escolha": "essencial", "next": destino,
        })
        self.assertRedirects(resposta, destino, status_code=303, fetch_redirect_response=False)

    @override_settings(PUBLIC_BASE_URL="https://revista.example.test")
    def test_busca_publica_usa_datas_editoriais_e_exporta_apenas_versoes_publicadas(self):
        from .models import VersaoPublicacao

        autora = Autor.objects.create(
            slug="perfil-publico", nome_completo="Nome reservado", identificacao_publica=Autor.Identificacao.USERNAME,
        )
        categoria = Categoria.objects.create(nome="História", slug="historia")
        for slug, titulo, dia in (
            ("atlas", "Atlas", 1), ("barco", "Barco", 2), ("oculto", "Documento reservado", 3),
        ):
            item = Publicacao.objects.create(slug=slug)
            versao = VersaoPublicacao.objects.create(
                publicacao=item, titulo=titulo, corpo="<p>Acervo público</p>", resumo="=Resumo",
                categoria=categoria, autor=autora, data_editorial=date(2026, 5, dia),
            )
            Publicacao.objects.filter(pk=item.pk).update(
                versao_atual=versao, versao_publica=versao if slug != "oculto" else None,
                publicada_em=timezone.now() if slug != "oculto" else None,
            )
        busca = reverse("editorial:busca")
        inicial = self.client.get(busca)
        self.assertEqual([item.slug for item in inicial.context["pagina"]], ["barco", "atlas"])
        resultado = self.client.get(busca, {"q": "Acervo", "ordem": "titulo_za", "data_de": "2026-05-01"})
        self.assertEqual([item.slug for item in resultado.context["pagina"]], ["barco", "atlas"])
        self.assertContains(resultado, 'value="perfil-publico"')
        self.assertNotContains(resultado, "Nome reservado")

        filtros = {"autor": autora.slug, "categoria": categoria.slug, "data_ate": "01/05/2026"}
        filtrado = self.client.get(busca, {**filtros, "export": "csv"})
        todos = self.client.get(busca, {**filtros, "export": "csv_all"})
        linhas = list(csv.DictReader(io.StringIO(b"".join(filtrado.streaming_content).decode())))
        self.assertEqual([linha["Título"] for linha in linhas], ["Atlas"])
        self.assertEqual(linhas[0]["Autores (nome completo)"], "'@perfil-publico")
        self.assertEqual(linhas[0]["Resumo"], "'=Resumo")
        self.assertTrue(linhas[0]["URL PDF"].startswith("https://revista.example.test/publicacao/"))
        linhas = csv.DictReader(io.StringIO(b"".join(todos.streaming_content).decode()))
        self.assertEqual([linha["Título"] for linha in linhas], ["Barco", "Atlas"])

    def test_cabecalho_exibe_links_configurados_e_apenas_logos_aprovados(self):
        from .models import ArquivoMidia, ConfiguracaoSite

        user = User.objects.create_superuser("marca", "marca@example.test", password=SENHA)
        entrar_verificado(self.client, user)
        dados = {
            "home_quantidade": 5, "acao_publica_rotulo": "Loja", "acao_publica_url": "https://loja.example.test/",
            "instagram_publico": "https://instagram.com/perfil",
        }
        url = reverse("editorial:configuracao")
        self.assertContains(self.client.post(url, {**dados, "acao_publica_url": "http://loja.example.test/"}), "Informe")
        self.assertEqual(self.client.post(url, dados).status_code, 302)
        foto = ArquivoMidia.objects.create(
            titulo="Logo de teste", tipo=ArquivoMidia.Tipo.IMAGEM, situacao=ArquivoMidia.Situacao.APROVADA,
            nome_arquivo="marca.png", content_type="image/png", tamanho=1, sha256="a" * 64,
        )
        ConfiguracaoSite.objects.filter(pk=1).update(logo_publico_claro=foto)
        imagem = reverse("editorial:midia_publica", args=[foto.pk])
        home = self.client.get("/")
        self.assertContains(home, f'src="{imagem}"')
        self.assertContains(home, 'href="https://loja.example.test/" target="_blank"')
        self.assertContains(home, 'href="https://instagram.com/perfil" target="_blank"')
        ArquivoMidia.objects.filter(pk=foto.pk).update(confidencial=True)
        self.assertNotContains(self.client.get("/"), imagem)
        self.assertEqual(self.client.get(imagem).status_code, 404)

    def test_envio_do_logo_completo_valida_imagem_e_reverte_envio_parcial(self):
        from tempfile import TemporaryDirectory

        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image

        from .models import ArquivoMidia, ConfiguracaoSite

        pasta = self.enterContext(TemporaryDirectory())
        self.enterContext(override_settings(OWNPAPER_NATIVE_MEDIA_ROOT=pasta))
        user = User.objects.create_superuser("marca-upload", "marca-upload@example.test", password=SENHA)
        entrar_verificado(self.client, user)
        png = io.BytesIO()
        Image.new("RGBA", (140, 72), (60, 90, 100, 255)).save(png, "PNG")
        url = reverse("editorial:configuracao")
        falha = self.client.post(url, {"home_quantidade": 5,
            "arquivo_logo_claro": SimpleUploadedFile("marca.png", png.getvalue()),
            "arquivo_logo_escuro": SimpleUploadedFile("invalido.png", b"arquivo invalido"),
        })
        self.assertContains(falha, "Não foi possível validar a imagem.")
        self.assertFalse(ArquivoMidia.objects.exists())
        sucesso = self.client.post(url, {"home_quantidade": 5,
            "arquivo_logo_claro": SimpleUploadedFile("marca.png", png.getvalue()),
        })
        self.assertEqual(sucesso.status_code, 302)
        logo = ConfiguracaoSite.objects.get().logo_publico_claro
        self.assertEqual(logo.situacao, ArquivoMidia.Situacao.APROVADA)
        imagem = reverse("editorial:midia_publica", args=[logo.pk])
        self.assertContains(self.client.get("/"), f'src="{imagem}"')
        self.assertEqual(self.client.get(imagem).headers["Content-Type"], "image/png")

    def test_logo_adaptavel_converte_svg_e_permite_usar_link_do_botao(self):
        from tempfile import TemporaryDirectory

        from django.core.files.uploadedfile import SimpleUploadedFile

        from .models import ConfiguracaoSite

        self.enterContext(override_settings(OWNPAPER_NATIVE_MEDIA_ROOT=self.enterContext(TemporaryDirectory())))
        user = User.objects.create_superuser("marca-adaptavel", "marca-adaptavel@example.test", password=SENHA)
        entrar_verificado(self.client, user)
        dados = {"acao_publica_rotulo": "Visite a revista", "acao_publica_url": "https://revista.example.test/",
                 "acao_publica_no_logo": "on"}
        svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 40"><rect x="8" y="8" width="56" height="24"/></svg>'
        url = reverse("editorial:configuracao")
        self.assertRedirects(self.client.post(url, {**dados, "arquivo_logo_adaptavel": SimpleUploadedFile("marca.svg", svg)}), url)
        logo = ConfiguracaoSite.objects.get().logo_publico_adaptavel
        imagem = reverse("editorial:midia_publica", args=[logo.pk])
        home = self.client.get("/")
        self.assertContains(home, f"mask-image: url('{imagem}')")
        self.assertContains(home, 'class="brand public-brand-default" href="https://revista.example.test/"')
        self.assertContains(home, 'href="/#ultimas-publicacoes"')
        resposta = self.client.get(imagem)
        self.assertEqual(resposta.headers["Content-Type"], "image/png")
        self.assertTrue(b"".join(resposta.streaming_content).startswith(b"\x89PNG"))

    def test_apoio_padrao_e_qr_pix_configurado(self):
        from binascii import crc_hqx
        from tempfile import TemporaryDirectory

        from django.core.files.uploadedfile import SimpleUploadedFile

        from . import padroes_site
        from .apoio import imagem_pix
        from .models import ConfiguracaoSite

        pasta = self.enterContext(TemporaryDirectory())
        self.enterContext(override_settings(OWNPAPER_NATIVE_MEDIA_ROOT=pasta, OWNPAPER_CLAMAV_ENABLED=False))

        self.assertContains(self.client.get("/"), padroes_site.DESCRICAO_OWNPAPER)
        self.assertContains(self.client.get("/"), f'href="{padroes_site.INSTAGRAM}"')
        self.assertContains(self.client.get("/"), f'href="{padroes_site.FACEBOOK}"')
        apoio = reverse("editorial:apoio")
        qr = reverse("editorial:apoio_pix_qr")
        self.assertEqual(self.client.get(qr).status_code, 404)

        user = User.objects.create_superuser("admin-apoio", "admin-apoio@example.test", password=SENHA)
        entrar_verificado(self.client, user)
        url = reverse("editorial:configuracao")
        painel = self.client.get(url)
        for campo, padrao in (("instagram_publico", padroes_site.INSTAGRAM), ("facebook_publico", padroes_site.FACEBOOK),
                              ("apoio_paypal", padroes_site.PAYPAL), ("apoio_buymeacoffee", padroes_site.BUY_ME_A_COFFEE),
                              ("apoio_apoiase", padroes_site.APOIA_SE), ("apoio_kofi", padroes_site.KO_FI)):
            self.assertEqual(painel.context["form"][campo].value(), padrao)
            self.assertContains(painel, f'name="{campo}"')
        self.assertContains(painel, "Texto que os leitores verão no botão do menu")
        self.assertContains(painel, "Endereço HTTPS que o botão abre")
        for nome in ("PayPal", "Buy Me a Coffee", "APOIA.se", "Ko-fi"):
            self.assertContains(self.client.get(apoio), f"Conhecer {nome}")

        chave = "apoio@example.test"
        conta = f"0014BR.GOV.BCB.PIX01{len(chave):02d}{chave}"
        dados_pix = f"00020126{len(conta):02d}{conta}5204000053039865802BR5908OWNPAPER6009SAO PAULO62070503***6304"
        codigo = f"{dados_pix}{crc_hqx(dados_pix.encode(), 0xFFFF):04X}"
        dados = {"apoio_ativo": "on", "apoio_pix": chave, "apoio_paypal": padroes_site.PAYPAL,
                 "apoio_buymeacoffee": padroes_site.BUY_ME_A_COFFEE, "apoio_buymeacoffee_ativo": "on",
                 "facebook_publico": padroes_site.FACEBOOK, "instagram_publico": ""}
        self.assertRedirects(self.client.post(url, {**dados, "apoio_pix_ativo": "on", "arquivo_apoio_pix_qr":
                                                   SimpleUploadedFile("pix.png", imagem_pix(codigo), "image/png")}), url)
        home = self.client.get("/")
        self.assertNotContains(home, f'href="{padroes_site.INSTAGRAM}"')
        self.assertContains(home, f'href="{padroes_site.FACEBOOK}"')
        pagina = self.client.get(apoio)
        self.assertContains(pagina, f'value="{chave}"')
        self.assertNotContains(pagina, codigo)
        self.assertContains(pagina, f'src="{qr}"')
        self.assertNotContains(pagina, padroes_site.PAYPAL)
        self.assertContains(pagina, padroes_site.BUY_ME_A_COFFEE)
        imagem = self.client.get(qr)
        self.assertEqual(imagem.headers["Content-Type"], "image/png")
        self.assertTrue(b"".join(imagem.streaming_content).startswith(b"\x89PNG"))
        self.assertRedirects(self.client.post(url, dados), url)
        config = ConfiguracaoSite.objects.get(pk=1)
        self.assertEqual(config.apoio_paypal, padroes_site.PAYPAL)
        self.assertIsNotNone(config.apoio_pix_qr_id)
        self.assertEqual(self.client.get(qr).status_code, 404)
        self.assertNotContains(self.client.get(apoio), chave)

        ConfiguracaoSite.objects.filter(pk=1).update(apoio_pix_qr=None, apoio_pix_codigo=codigo, apoio_pix_ativo=True)
        self.assertContains(self.client.get(apoio), f'value="{chave}"')
        self.assertNotContains(self.client.get(apoio), codigo)
        self.assertTrue(self.client.get(qr).content.startswith(b"\x89PNG"))

    @override_settings(PUBLIC_BASE_URL="https://revista.example.test")
    def test_urls_legadas_de_login_apoio_e_robots(self):
        from .models import ConfiguracaoSite

        self.assertRedirects(
            self.client.get("/admin/login/?next=/admin/"),
            "/account/login/?next=/admin/", fetch_redirect_response=False,
        )
        ConfiguracaoSite.objects.filter(pk=1).update(apoio_ativo=False)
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
        ConfiguracaoSite.objects.filter(pk=1).update(paginas_funcionais={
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
    @override_settings(OWNPAPER_ANALYTICS_ATIVO=True, OWNPAPER_PRIVACIDADE_CONTROLADOR="Editora de teste",
                       OWNPAPER_PRIVACIDADE_CONTATO="dados@example.test")
    def test_pagina_unificada_e_atalho_do_gerenciamento(self):
        from .models import PaginaInstitucional, VersaoInstitucional

        termos = PaginaInstitucional.objects.create(caminho="termos-de-uso")
        termos.versao_publica = VersaoInstitucional.objects.create(
            pagina=termos, titulo="Termos da instalação", corpo="<p>Texto institucional dos termos.</p>",
        )
        termos.save(update_fields=["versao_publica"])
        politica = reverse("editorial:privacidade_publica")
        preferencias = reverse("editorial:preferencias_privacidade")
        destino = politica + "?gerenciar=1#gerenciar-cookies"
        inicio = self.client.get("/")
        self.assertContains(inicio, f'href="{politica}">Privacidade, dados e termos')
        self.assertNotContains(inicio, "data-gerenciar-cookies")
        pagina = self.client.get(politica)
        self.assertContains(pagina, 'href="?gerenciar=1#gerenciar-cookies" data-gerenciar-cookies')
        for texto in ("Privacidade e dados", "Termos de uso", "Política de cookies", "Editora de teste",
                      "dados@example.test", "Texto institucional dos termos.", reverse("editorial:pedido_privacidade")):
            self.assertContains(pagina, texto)
        self.assertContains(pagina, 'name="escolha" value="essencial"')
        self.assertContains(pagina, "Usamos cookies essenciais para o acesso e os formulários. Você pode permitir cookies opcionais para estatísticas.")
        self.assertContains(pagina, "Saiba mais sobre cookies")
        self.assertRedirects(self.client.get(reverse("editorial:cookies")), politica + "#politica-cookies")
        self.assertRedirects(self.client.get(reverse("editorial:termos_publicos")), politica + "#termos-de-uso")
        self.assertRedirects(self.client.get(preferencias), destino)
        resposta = self.client.post(preferencias, {"escolha": "essencial"}, follow=True)
        self.assertRedirects(resposta, politica + "#politica-cookies", status_code=303)
        self.assertContains(resposta, "Apenas cookies essenciais.")

    def test_cookies_padrao_e_total_publico_incluem_a_primeira_visita_consentida(self):
        from .models import VersaoPublicacao, VisitaPublica

        publicacao = Publicacao.objects.create(slug="visita-à-praça")
        publicacao.versao_publica = VersaoPublicacao.objects.create(publicacao=publicacao, titulo="Visita", corpo="<p>Texto</p>")
        publicacao.save(update_fields=["versao_publica"])
        url = publicacao.get_absolute_url()
        destino = reverse("editorial:preferencias_privacidade")
        politica = self.client.get(reverse("editorial:privacidade_publica"))
        self.assertContains(politica, "Estatísticas opcionais")
        self.assertContains(politica, reverse("editorial:pedido_privacidade"))
        self.assertContains(self.client.get(url), 'aria-label="0 visualizações"')
        self.assertFalse(VisitaPublica.objects.exists())
        self.client.post(destino, {"escolha": "todos"})
        self.assertContains(self.client.get(url), 'aria-label="1 visualização"')
        self.assertContains(self.client.get(url), 'aria-label="1 visualização"')
        self.assertEqual(VisitaPublica.objects.count(), 1)
        self.assertContains(Client().get(reverse("editorial:publicacoes")), 'aria-label="1 visualização"')

    def test_metricas_respeitam_escolha_e_contam_uma_visita_por_pagina_e_dia(self):
        from .models import VisitaPublica

        visitante = Client()
        url = reverse("editorial:preferencias_privacidade")
        self.assertContains(visitante.get("/"), 'name="escolha" value="essencial"')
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


@override_settings(
    PUBLIC_BASE_URL="https://revista.example.test",
    OWNPAPER_OAUTH_LEITOR={"google": ("id-google", "segredo-google"), "orcid": ("id-orcid", "segredo-orcid")},
)
class OAuthLeitorTests(TestCase):
    def iniciar(self, provedor, destino="/quiz/"):
        entrada = self.client.post(reverse("editorial:oauth_leitor_iniciar", args=[provedor]), {"next": destino})
        self.assertEqual(entrada.status_code, 302)
        return parse_qs(urlsplit(entrada.url).query)

    def test_vincula_orcid_no_perfil_preservando_a_conta_de_leitor(self):
        from .leitores import SESSAO_LEITOR
        from .models import IdentidadeLeitor, Leitor

        titular = Leitor.objects.create(email="conta@example.test", nome="Pessoa", nome_usuario="pessoa",
                                       email_verificado_em=timezone.now())
        outra = Leitor.objects.create(email="outra@example.test", nome="Outra", nome_usuario="outra",
                                     email_verificado_em=timezone.now())
        IdentidadeLeitor.objects.create(provedor="orcid", sujeito="0000-0001-5109-3700", leitor=outra)
        sessao = self.client.session
        sessao[SESSAO_LEITOR] = {"pk": titular.pk, "fim": int(timezone.now().timestamp()) + 600}
        sessao.save()
        perfil = reverse("editorial:perfil_leitor")
        iniciar = reverse("editorial:oauth_leitor_iniciar", args=["orcid"])
        retorno = reverse("editorial:oauth_leitor_retorno", args=["orcid"])
        self.assertContains(self.client.get(perfil), "Vincular meu ORCID")

        def vincular(orcid):
            inicio = self.client.post(iniciar, {"vincular": "1", "next": perfil})
            estado = parse_qs(urlsplit(inicio.url).query)["state"][0]
            with patch("editorial.oauth_leitor._json", return_value={"orcid": orcid, "access_token": "token"}):
                return self.client.get(retorno, {"state": estado, "code": "codigo"})

        self.assertRedirects(vincular("0000-0001-5109-3700"), perfil)
        titular.refresh_from_db()
        self.assertEqual(titular.orcid, "")
        self.assertRedirects(vincular("0000-0002-1825-0097"), perfil)
        titular.refresh_from_db()
        self.assertEqual(titular.orcid, "0000-0002-1825-0097")
        self.assertEqual(self.client.session[SESSAO_LEITOR]["pk"], titular.pk)
        self.assertContains(self.client.get(perfil), "ORCID vinculado")

    def test_google_pkce_consume_estado_e_abre_sessao_associada_ao_identificador(self):
        from .leitores import SESSAO_LEITOR
        from .models import IdentidadeLeitor, Leitor

        self.assertContains(self.client.get(reverse("editorial:entrar_leitor")), "Continuar com Google")
        parametros = self.iniciar("google")
        self.assertEqual(parametros["code_challenge_method"], ["S256"])
        retorno = reverse("editorial:oauth_leitor_retorno", args=["google"])
        with patch("editorial.oauth_leitor._json", side_effect=[{"access_token": "token-de-teste"}, {
            "sub": "id-estavel", "email": "exemplo@gmail.com", "email_verified": True, "name": "Pessoa",
        }]) as consulta:
            self.client.get(retorno, {"code": "codigo", "state": "estado-invalido"})
            consulta.assert_not_called()
            resposta = self.client.get(retorno, {"code": "codigo", "state": parametros["state"][0]})
            self.assertEqual(urlsplit(resposta.url).path, reverse("editorial:cadastro_leitor"))
            self.client.get(retorno, {"code": "codigo", "state": parametros["state"][0]})
            self.assertEqual(consulta.call_count, 2)
        self.assertFalse(Leitor.objects.exists())
        self.assertNotIn(SESSAO_LEITOR, self.client.session)
        self.assertContains(self.client.get(resposta.url), 'value="Pessoa"')
        self.assertRedirects(self.client.post(resposta.url, {"nome": "Pessoa Silva", "nome_usuario": "pessoa"}), "/quiz/")
        identidade = IdentidadeLeitor.objects.get(provedor="google", sujeito="id-estavel")
        self.assertEqual(identidade.leitor.nome, "Pessoa Silva")
        self.assertEqual(identidade.leitor.nome_usuario, "pessoa")
        self.assertEqual(self.client.session[SESSAO_LEITOR]["pk"], identidade.leitor_id)

    def test_modal_preserva_sessao_e_retoma_vinculo_ao_voltar_do_orcid(self):
        inicio = self.client.post(reverse("editorial:oauth_leitor_iniciar", args=["orcid"]), {
            "modal": "1", "next": "/publicacoes/teste/#comentarios",
        }).json()
        estado = parse_qs(urlsplit(inicio["url"]).query)["state"][0]
        retorno = reverse("editorial:oauth_leitor_retorno", args=["orcid"])
        progresso = reverse("editorial:oauth_leitor_progresso")
        canal = {"canal": inicio["canal"]}
        self.assertEqual(self.client.get(progresso, canal).json(), {"resultado": "pendente"})
        perfil = {"sujeito": "0000-0002-1825-0097", "nome": "Pessoa", "email": ""}
        with patch("editorial.oauth_leitor.perfil", return_value=perfil) as consulta:
            self.client.get(retorno, {"code": "codigo", "state": "estado-incorreto"})
            consulta.assert_not_called()
            resposta = self.client.get(retorno, {"code": "codigo", "state": estado})
        self.assertContains(resposta, "Continue no formulário que estava aberto")
        self.assertEqual(self.client.get(progresso, canal).json(), {"resultado": "vinculo"})
        self.assertEqual(Client().get(progresso, canal).json(), {"resultado": "pendente"})
        self.assertContains(
            self.client.get(reverse("editorial:entrar_leitor"), {"modal": "1"}),
            "para vincular o acesso pelo ORCID",
        )

    def test_modal_do_google_notifica_sucesso_depois_da_rotacao_da_sessao(self):
        from .leitores import SESSAO_LEITOR
        from .models import Leitor

        Leitor.objects.create(email="pessoa@gmail.com", nome="Pessoa", nome_usuario="pessoa", email_verificado_em=timezone.now())
        inicio = self.client.post(reverse("editorial:oauth_leitor_iniciar", args=["google"]), {"modal": "1"}).json()
        estado = parse_qs(urlsplit(inicio["url"]).query)["state"][0]
        anterior = self.client.session.session_key
        retorno = reverse("editorial:oauth_leitor_retorno", args=["google"])
        with patch("editorial.oauth_leitor.perfil", return_value={
            "sujeito": "id-google-teste", "nome": "Pessoa", "email": "pessoa@gmail.com",
        }):
            resposta = self.client.get(retorno, {"code": "codigo", "state": estado})
        self.assertContains(resposta, "Acesso confirmado.")
        self.assertNotEqual(self.client.session.session_key, anterior)
        self.assertIn(SESSAO_LEITOR, self.client.session)
        self.assertEqual(
            self.client.get(reverse("editorial:oauth_leitor_progresso"), {"canal": inicio["canal"]}).json(),
            {"resultado": "sucesso"},
        )
        anterior_client = Client()
        anterior_client.cookies[settings.SESSION_COOKIE_NAME] = anterior
        consulta_atrasada = anterior_client.get(reverse("editorial:oauth_leitor_progresso"), {"canal": inicio["canal"]})
        self.assertEqual(consulta_atrasada.json(), {"resultado": "pendente"})
        self.assertNotIn(settings.SESSION_COOKIE_NAME, consulta_atrasada.cookies)

    def test_modal_do_google_permite_completar_perfil_existente_e_trocar_nome_de_usuario(self):
        from .leitores import SESSAO_LEITOR
        from .models import IdentidadeLeitor, Leitor

        leitor = Leitor.objects.create(email="pessoa@gmail.com", nome="Pessoa antiga", email_verificado_em=timezone.now())
        identidade = IdentidadeLeitor.objects.create(leitor=leitor, provedor="google", sujeito="id-google-teste")
        Leitor.objects.create(email="outra@example.test", nome="Outra Pessoa", nome_usuario="ocupado", email_verificado_em=timezone.now())
        inicio = self.client.post(reverse("editorial:oauth_leitor_iniciar", args=["google"]), {"modal": "1", "next": "/quiz/"}).json()
        estado = parse_qs(urlsplit(inicio["url"]).query)["state"][0]
        retorno = reverse("editorial:oauth_leitor_retorno", args=["google"])
        with patch("editorial.oauth_leitor.perfil", return_value={
            "sujeito": identidade.sujeito, "nome": "Nome do provedor", "email": leitor.email,
        }):
            self.assertContains(self.client.get(retorno, {"code": "codigo", "state": estado}), "concluir seu cadastro")
        progresso = reverse("editorial:oauth_leitor_progresso")
        self.assertEqual(self.client.get(progresso, {"canal": inicio["canal"]}).json(), {"resultado": "cadastro"})
        self.assertNotIn(SESSAO_LEITOR, self.client.session)
        cadastro = reverse("editorial:cadastro_leitor") + "?modal=1"
        self.assertContains(self.client.get(cadastro), 'value="Pessoa antiga"')
        self.assertContains(self.client.post(cadastro, {"nome": "Nome Completo", "nome_usuario": "Ocupado"}), "já está em uso")
        self.assertRedirects(self.client.post(cadastro, {"nome": "Nome Completo", "nome_usuario": "Disponivel"}), "/quiz/")
        self.assertEqual(self.client.session[SESSAO_LEITOR]["pk"], leitor.pk)
        perfil = reverse("editorial:perfil_leitor")
        self.assertEqual(Client().get(perfil).status_code, 302)
        self.assertContains(self.client.get(perfil), 'value="disponivel"')
        self.assertContains(self.client.post(perfil, {"nome": "Nome Completo", "nome_usuario": "OCUPADO"}), "já está em uso")
        Leitor.objects.filter(pk=leitor.pk).update(nome_usuario="disponivel-legado")
        self.assertRedirects(self.client.post(perfil, {"nome": "Nome atualizado", "nome_usuario": "disponivel-legado"}), "/")
        leitor.refresh_from_db()
        self.assertEqual(leitor.nome_usuario, "disponivel-legado")
        self.assertContains(self.client.post(perfil, {"nome": "Nome Completo", "nome_usuario": "novo-nome"}),
                            "Use apenas letras de a a z e números de 0 a 9.")
        self.assertRedirects(self.client.post(perfil, {"nome": "Nome Completo", "nome_usuario": "NovoNome"}), "/")
        leitor.refresh_from_db()
        self.assertEqual(leitor.nome_publico, "novonome")
        self.assertEqual(IdentidadeLeitor.objects.get().leitor_id, leitor.pk)

    def test_orcid_vincula_a_conta_depois_do_codigo_de_email(self):
        from .models import EmailFila, IdentidadeLeitor

        parametros = self.iniciar("orcid")
        retorno = reverse("editorial:oauth_leitor_retorno", args=["orcid"])
        with patch("editorial.oauth_leitor._json", return_value={"orcid": "0000-0002-1825-0097", "name": "Pessoa", "access_token": "token"}):
            resposta = self.client.get(retorno, {"code": "codigo", "state": parametros["state"][0]})
        self.assertContains(self.client.get(resposta.url), "para vincular o acesso pelo ORCID")
        self.assertFalse(IdentidadeLeitor.objects.exists())
        entrada = self.client.post(reverse("editorial:entrar_leitor"), {"email": "pessoa@example.test", "consentimento": "on", "next": "/quiz/"})
        codigo = re.search(r"\b[0-9]{6}\b", EmailFila.objects.get().texto).group()
        cadastro = self.client.post(entrada.url, {"codigo": codigo, "next": "/quiz/"})
        self.assertEqual(urlsplit(cadastro.url).path, reverse("editorial:cadastro_leitor"))
        self.assertContains(self.client.get(cadastro.url), 'value="Pessoa"')
        self.assertContains(self.client.get(cadastro.url), 'name="exibir_orcid"')
        self.assertFalse(IdentidadeLeitor.objects.exists())
        self.assertRedirects(self.client.post(cadastro.url, {"nome": "Pessoa", "nome_usuario": "pessoa", "exibir_orcid": "on"}), "/quiz/")
        identidade = IdentidadeLeitor.objects.get(sujeito="0000-0002-1825-0097")
        self.assertEqual(identidade.leitor.email, "pessoa@example.test")
        self.assertEqual(identidade.leitor.orcid, identidade.sujeito)
        self.assertTrue(identidade.leitor.exibir_orcid)
        self.client.post(reverse("editorial:sair_leitor"))
        parametros = self.iniciar("orcid")
        with patch("editorial.oauth_leitor._json", return_value={"orcid": identidade.sujeito, "access_token": "token"}):
            self.assertRedirects(self.client.get(retorno, {"code": "codigo", "state": parametros["state"][0]}), "/quiz/")
        self.assertEqual(EmailFila.objects.count(), 1)


@override_settings(
    PUBLIC_BASE_URL="https://revista.example.test", OWNPAPER_TURNSTILE_SITE_KEY="chave-publica",
    OWNPAPER_TURNSTILE_SECRET_KEY="chave-privada",
)
class TurnstileTests(TestCase):
    def test_contato_exige_token_valido_para_acao_e_dominio(self):
        from .models import MensagemContato

        url = reverse("editorial:contato")
        dados = {"nome": "Pessoa", "email": "contato@example.test", "mensagem": "Olá", "consentimento": "on"}
        self.assertContains(self.client.get(url), 'data-sitekey="chave-publica" data-action="contato"')
        self.assertNotContains(self.client.get(url), "chave-privada")
        self.assertContains(self.client.post(url, dados), "Conclua a verificação de segurança")
        with patch("editorial.turnstile.urlopen") as consulta:
            resposta = consulta.return_value.__enter__.return_value
            for action, hostname in (("newsletter_inscrever", "revista.example.test"), ("contato", "outro.example.test")):
                resposta.read.return_value = json.dumps({"success": True, "hostname": hostname, "action": action}).encode()
                self.assertContains(self.client.post(url, {**dados, "cf-turnstile-response": "teste"}), "foi recusada")
            self.assertFalse(MensagemContato.objects.exists())
            resposta.read.return_value = b'{"success":true,"hostname":"revista.example.test","action":"contato"}'
            self.assertRedirects(self.client.post(url, {**dados, "cf-turnstile-response": "teste"}), url)
        self.assertEqual(MensagemContato.objects.count(), 1)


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
            "titulo": "Artigo com notas", "slug": "artigo-com-notas",
            "resumo": "<p>Resumo [[n:nota]].</p>", "corpo": "<p>[[a:bloco]]Ver [[n:nota]] e [[n:outra]].</p>",
            "complementos-TOTAL_FORMS": 1, "complementos-INITIAL_FORMS": 0,
            "complementos-0-tipo": "n", "complementos-0-marcadores": "nota, outra",
            "complementos-0-titulo": "Nota do artigo", "complementos-0-texto": "<p>Explicação.</p><script>indevido</script>",
        })
        self.assertEqual(res.status_code, 302)
        pub = Publicacao.objects.get()
        self.assertEqual(self.client.post(res.url, {"acao": "publicar", "versao": pub.versao_atual_id}).status_code, 302)
        site = Client().get(pub.get_absolute_url())
        self.assertContains(site, 'id="bloco"')
        self.assertContains(site, 'href="#nota-nota"', count=2)
        self.assertContains(site, 'href="#nota-outra"', count=1)
        self.assertContains(site, 'id="nota-src-nota"', count=1)
        self.assertContains(site, 'id="complemento-1"', count=1)
        self.assertContains(site, 'href="#complemento-1-origem-2"', count=1)
        self.assertContains(site, "Notas de rodapé")
        self.assertContains(site, "<p>Explicação.</p>")
        self.assertNotContains(site, "indevido")


@override_settings(OWNPAPER_PANEL_TERMS_REQUIRED=False)
class PublicacaoPdfTests(TestCase):
    def test_pdf_respeita_layout_e_repete_o_cabecalho_de_tabela_publicada(self):
        from pypdf import PdfReader

        from .models import VersaoPublicacao

        admin = User.objects.create_superuser("layout-publico", "layout@example.test", password=SENHA)
        entrar_verificado(self.client, admin)
        url = reverse("editorial:configuracao")
        dados = {"home_quantidade": 5, "pdf_papel": "letter", "pdf_orientacao": "landscape",
                 "pdf_fonte": "Helvetica", "pdf_tamanho_fonte": 12,
                 "pdf_margem_vertical": 25, "pdf_margem_horizontal": 30}
        self.assertContains(self.client.get(url), "Layout dos PDFs de publicações")
        self.assertContains(self.client.post(url, {**dados, "pdf_margem_horizontal": 0}), "maior ou igual a 5")
        self.assertEqual(self.client.post(url, dados).status_code, 302)
        linhas = "".join(f"<tr><td>Período {indice}</td><td>Registro {indice:02d}</td></tr>" for indice in range(60))
        tabela = f"<table><thead><tr><th>Horário</th><th>Observação</th></tr></thead><tbody>{linhas}</tbody></table>"
        publicacao = Publicacao.objects.create(slug="registro-tabela")
        publicacao.versao_publica = VersaoPublicacao.objects.create(publicacao=publicacao, titulo="Registro", corpo=tabela)
        publicacao.save(update_fields=["versao_publica"])
        resposta = Client().get(reverse("editorial:publicacao_pdf", args=[publicacao.pk]))
        self.assertEqual(resposta.headers["Content-Type"], "application/pdf")
        pdf = PdfReader(io.BytesIO(resposta.content))
        self.assertEqual((float(pdf.pages[0].mediabox.width), float(pdf.pages[0].mediabox.height)), (792.0, 612.0))
        paginas = [pagina.extract_text() for pagina in pdf.pages]
        self.assertGreater(len(paginas), 1)
        self.assertGreater(sum("Horário" in pagina for pagina in paginas), 1)
        self.assertIn("Registro 59", "\n".join(paginas))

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
    def test_termos_publicos_padrao_e_substituicao_por_pagina_editorial(self):
        from .models import PaginaInstitucional, VersaoInstitucional

        url = reverse("editorial:privacidade_publica")
        self.assertContains(self.client.get(url), "Autoria e republicação")
        self.assertContains(self.client.get(reverse("editorial:home")), f'href="{url}">Privacidade, dados e termos')
        pagina = PaginaInstitucional.objects.create(caminho="termos-de-uso")
        pagina.versao_publica = VersaoInstitucional.objects.create(
            pagina=pagina, titulo="Termos da revista", corpo="<p>Condições personalizadas.</p>",
        )
        pagina.save(update_fields=["versao_publica"])
        self.assertContains(self.client.get(url), "Condições personalizadas.")

    def test_exporta_so_o_email_confirmado_e_exclusao_tem_prazo(self):
        from django.core import mail

        from .dados_pessoais import processar
        from .envios import processar_fila
        from .models import (
            ArquivoMidia, Autor, Avaliacao, Comentario, HistoricoQuiz, InscritoNewsletter, Leitor,
            MensagemContato, PedidoPrivacidade, SessaoQuiz, Submissao, VersaoPublicacao,
        )

        email = "titular@example.test"
        leitor = Leitor.objects.create(email=email, nome="Nome da pessoa", nome_usuario="nome-publico", email_verificado_em=timezone.now())
        autor = Autor.objects.create(leitor=leitor, slug="nome-da-pessoa", nome_completo=leitor.nome, email=email)
        publicacao = Publicacao.objects.create(slug="materia-preservada")
        publicacao.versao_publica = VersaoPublicacao.objects.create(
            publicacao=publicacao, titulo="Matéria preservada", autor=autor, corpo="<p>Texto editorial.</p>",
        )
        publicacao.save(update_fields=["versao_publica"])
        comentario = Comentario.objects.create(
            publicacao=publicacao, autor=leitor, texto="Comentário preservado.", estado=Comentario.Estado.APROVADO,
        )
        nota = Avaliacao.objects.create(publicacao=publicacao, autor=leitor, nota=8)
        sessao = SessaoQuiz.objects.create(leitor=leitor, titulo="Sessão preservada")
        historico = HistoricoQuiz.objects.create(tipo="sessao", id_legado=12, leitor=leitor, registrado_em=timezone.now())
        midia = ArquivoMidia.objects.create(
            tipo=ArquivoMidia.Tipo.DOCUMENTO, confidencial=True, nome_arquivo="proposta.pdf", tamanho=100,
        )
        submissao = Submissao.objects.create(
            leitor=leitor, arquivo=midia, titulo="Proposta preservada", nome_publico=leitor.nome,
        )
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
        self.assertEqual(res.json()["conta_publica"][0]["nome_usuario"], "nome-publico")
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
        leitor.refresh_from_db()
        self.assertEqual(leitor.nome_usuario, "")
        self.assertFalse(InscritoNewsletter.objects.filter(email=email).exists())
        self.assertFalse(MensagemContato.objects.filter(email=email).exists())
        self.assertTrue(MensagemContato.objects.filter(email="outra@example.test").exists())
        for item in (autor, comentario, nota, sessao, historico, submissao):
            item.refresh_from_db()
        self.assertIsNone(comentario.autor_id)
        self.assertIsNone(nota.autor_id)
        self.assertIsNone(sessao.leitor_id)
        self.assertIsNone(historico.leitor_id)
        self.assertIsNone(submissao.leitor_id)
        self.assertEqual(submissao.nome_publico, "")
        self.assertEqual(autor.assinatura_publica, "Autoria anonimizada")
        self.assertIsNone(autor.leitor_id)
        self.assertEqual(autor.email, "")
        materia = self.client.get(publicacao.get_absolute_url())
        self.assertContains(materia, "Texto editorial.")
        self.assertContains(materia, "Comentário preservado.")
        self.assertNotContains(materia, "Nome da pessoa")
