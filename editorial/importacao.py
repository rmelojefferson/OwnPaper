from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import serializers
from django.core.exceptions import ValidationError
from django.core.management.color import no_style
from django.db import connection, transaction
from django.utils.dateparse import parse_datetime
from django_otp.plugins.otp_static.models import StaticDevice, StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice

from .models import Autor, PerfilPainel


def _importar_dispositivos(registros, modelo):
    for objeto in serializers.deserialize("python", registros):
        if not isinstance(objeto.object, modelo):
            raise ValidationError("O arquivo contém um tipo de dispositivo inesperado.")
        objeto.object.save(force_insert=True)


@transaction.atomic
def importar_contas(dados):
    if dados.get("formato") != "ownpaper-contas-v1":
        raise ValidationError("Formato de contas desconhecido.")
    User = get_user_model()
    modelos = [User, PerfilPainel, Autor, TOTPDevice, StaticDevice, StaticToken]
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("LOCK TABLE auth_user IN SHARE ROW EXCLUSIVE MODE")
    if any(modelo.objects.exists() for modelo in modelos):
        raise ValidationError("O banco de destino já contém contas, perfis, autores ou autenticadores.")

    papeis = {
        str(pk): Group.objects.get_or_create(name=nome)[0]
        for pk, nome in dados["papeis"].items()
    }
    for registro in dados["auth"]:
        if registro["model"] != User._meta.label_lower:
            raise ValidationError("O arquivo contém um tipo de conta inesperado.")
        campos = dict(registro["fields"])
        grupos = [papeis[str(pk)] for pk in campos.pop("groups")]
        user = User.objects.create(pk=registro["pk"], **campos)
        user.groups.set(grupos)

    for campos in dados["perfis"]:
        PerfilPainel.objects.create(**campos, primeiro_acesso_pendente=False)
    for campos in dados["autores"]:
        campos = dict(campos)
        campos["usuario_id"] = campos.pop("usuario_admin_id")
        campos["slug"] = campos.pop("username")
        campos.setdefault("exibir_orcid", bool(campos.get("orcid")))
        Autor.objects.create(**campos)

    _importar_dispositivos(dados["otp"], TOTPDevice)
    _importar_dispositivos(dados["dispositivos_recuperacao"], StaticDevice)
    _importar_dispositivos(dados["codigos_recuperacao"], StaticToken)

    with connection.cursor() as cursor:
        for sql in connection.ops.sequence_reset_sql(no_style(), modelos):
            cursor.execute(sql)
    return len(dados["auth"])


@transaction.atomic
def importar_indexador(dados):
    from django.utils.dateparse import parse_datetime

    from .models import AutorRegistro, RegistroIndexador

    if dados.get("formato") != "ownpaper-indexador-v1":
        raise ValidationError("Formato de indexador desconhecido.")
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("LOCK TABLE editorial_registroindexador IN SHARE ROW EXCLUSIVE MODE")
    if RegistroIndexador.objects.exists():
        raise ValidationError("O indexador de destino já tem registros.")
    datas = {}
    registros = []
    for campos in dados["registros"]:
        campos = dict(campos)
        datas[campos["id"]] = {
            chave: parse_datetime(campos.pop(chave))
            for chave in ("criado_em", "atualizado_em")
        }
        registros.append(RegistroIndexador(**campos))
    RegistroIndexador.objects.bulk_create(registros, batch_size=1_000)
    for registro in registros:
        for chave, data in datas[registro.pk].items():
            setattr(registro, chave, data)
    RegistroIndexador.objects.bulk_update(registros, ["criado_em", "atualizado_em"], batch_size=500)
    AutorRegistro.objects.bulk_create([
        AutorRegistro(
            id=campos["id"],
            registro_id=campos["registro_id"],
            nome=campos["nome"],
            orcid=campos["orcid"],
            ordem=max(0, campos.get("sort_order") or 0),
        )
        for campos in dados["autores"]
    ], batch_size=1_000)
    with connection.cursor() as cursor:
        for sql in connection.ops.sequence_reset_sql(no_style(), [RegistroIndexador, AutorRegistro]):
            cursor.execute(sql)
    return len(registros)


@transaction.atomic
def importar_auditoria(dados):
    from django.utils.dateparse import parse_datetime

    from .auditoria import calcular_hash
    from .models import AuditLog, CabecaAuditoria

    if dados.get("formato") != "ownpaper-auditoria-v1":
        raise ValidationError("Formato de auditoria desconhecido.")
    cabeca = CabecaAuditoria.objects.select_for_update().get(pk=1)
    if cabeca.sequencia or AuditLog.objects.exists():
        raise ValidationError("A auditoria de destino já contém registros.")
    anterior = ""
    registros = []
    for sequencia, campos in enumerate(dados["registros"], start=1):
        campos = dict(campos)
        for chave in ("criado_em", "assinado_em"):
            campos[chave] = parse_datetime(campos[chave])
        registro = AuditLog(**campos)
        if (
            registro.sequencia != sequencia or registro.hash_anterior != anterior
            or registro.hash_registro != calcular_hash(registro)
        ):
            raise ValidationError(f"Cadeia inválida na sequência {sequencia}.")
        registros.append(registro)
        anterior = registro.hash_registro
    AuditLog.objects.bulk_create(registros, batch_size=1_000)
    cabeca.sequencia = len(registros)
    cabeca.hash_registro = anterior
    cabeca.save(update_fields=["sequencia", "hash_registro"])
    with connection.cursor() as cursor:
        for sql in connection.ops.sequence_reset_sql(no_style(), [AuditLog]):
            cursor.execute(sql)
    return len(registros)


def _versao_institucional(pagina, payload):
    from .html import sanitizar_html
    from .models import VersaoInstitucional

    payload = dict(payload)
    criada_em = payload.pop("criada_em", None)
    for campo in ("resumo", "corpo"):
        payload[campo] = sanitizar_html(payload[campo])
    versao = VersaoInstitucional.objects.create(pagina=pagina, **payload)
    if criada_em:
        VersaoInstitucional.objects.filter(pk=versao.pk).update(criada_em=parse_datetime(criada_em))
    return versao


@transaction.atomic
def importar_paginas(dados):
    from .enderecos import validar_caminho
    from .models import PaginaInstitucional

    if dados.get("formato") != "ownpaper-institucional-v1":
        raise ValidationError("Formato de páginas desconhecido.")
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("LOCK TABLE editorial_paginainstitucional IN SHARE ROW EXCLUSIVE MODE")
    if PaginaInstitucional.objects.exists():
        raise ValidationError("O destino já possui páginas institucionais.")
    for registro in dados["paginas"]:
        pagina = PaginaInstitucional.objects.create(pk=registro["id"], caminho=validar_caminho(registro["caminho"]))
        atual = _versao_institucional(pagina, registro["atual"])
        publica = registro["publica"]
        if publica is not None:
            pagina.versao_publica = atual if publica == registro["atual"] else _versao_institucional(pagina, publica)
        pagina.versao_atual = atual
        pagina.save(update_fields=["versao_publica", "versao_atual"])
        if registro["atualizada_em"]:
            PaginaInstitucional.objects.filter(pk=pagina.pk).update(
                atualizada_em=parse_datetime(registro["atualizada_em"]),
            )
    with connection.cursor() as cursor:
        for sql in connection.ops.sequence_reset_sql(no_style(), [PaginaInstitucional]):
            cursor.execute(sql)
    return len(dados["paginas"])


def _salvar_versao_publicacao(publicacao, dado):
    from .html import sanitizar_html
    from .models import Coautoria, VersaoPublicacao

    campos = dict(dado)
    tags = campos.pop("tags")
    perguntas = campos.pop("perguntas")
    autorias = campos.pop("autorias")
    anexos = campos.pop("anexos", [])
    criada_em = campos.pop("criada_em")
    campos["corpo"] = sanitizar_html(campos["corpo"])
    campos["resumo"] = sanitizar_html(campos["resumo"])
    versao = VersaoPublicacao.objects.create(publicacao=publicacao, **campos)
    versao.tags.set(tags)
    versao.perguntas.set(perguntas)
    versao.anexos.set(anexos)
    Coautoria.objects.bulk_create([Coautoria(versao=versao, **item) for item in autorias])
    if criada_em:
        VersaoPublicacao.objects.filter(pk=versao.pk).update(criada_em=parse_datetime(criada_em))
    return versao


def _criar_historico(modelo, registros, campo_data):
    objetos = [modelo(**registro) for registro in registros]
    datas = [getattr(objeto, campo_data) for objeto in objetos]
    modelo.objects.bulk_create(objetos, batch_size=500)
    for objeto, data in zip(objetos, datas, strict=True):
        setattr(objeto, campo_data, data)
    modelo.objects.bulk_update(objetos, [campo_data], batch_size=500)


def _salvar_interacoes(publicacao, comentarios, avaliacoes, comentarios_revisao, revisoes):
    from .models import Avaliacao, Comentario, ComentarioRevisao

    estados = {"pendente": "pendente", "aprovado": "aprovado", "rejeitado": "recusado"}
    ids = {item["id"] for item in comentarios} | {None}
    if any(item["comentario_pai_id"] not in ids for item in comentarios):
        raise ValidationError("Há uma resposta cujo comentário original está em outra publicação ou está ausente.")
    ids_revisoes = {item["id"] for item in revisoes} | {None}
    if any(item["revisao_id"] not in ids_revisoes for item in comentarios_revisao):
        raise ValidationError("Há um comentário cuja revisão está em outra publicação ou está ausente.")

    _criar_historico(Comentario, [{
        "id": item["id"], "publicacao": publicacao, "autor_id": item["usuario_id"],
        "resposta_a_id": item["comentario_pai_id"], "texto": item["texto"],
        "estado": estados[item["status"]], "criado_em": item["criado_em"],
        "moderado_em": item["atualizado_em"] if item["status"] != "pendente" else None,
        "sinalizado_conteudo": item["sinalizado_conteudo"],
        "editado_moderacao_em": (item["editado_moderacao_em"] or item["atualizado_em"])
        if item["editado_pela_moderacao"] else None,
    } for item in comentarios], "criado_em")
    _criar_historico(Avaliacao, [{
        "id": item["id"], "publicacao": publicacao, "nota": item["valor_meio"], "criada_em": item["criado_em"],
    } for item in avaliacoes], "criada_em")
    _criar_historico(ComentarioRevisao, [{
        "id": item["id"], "versao": publicacao.versao_atual, "revisao_id": item["revisao_id"],
        "revisor_id": item["criado_por_id"], "trecho": item["trecho"], "sugestao": item["sugestao"],
        "contexto": "\n\n".join(filter(None, (item["contexto_antes"], item["contexto_depois"]))),
        "comentario": item["comentario"], "criado_em": item["criado_em"],
        "resolvido_em": (item["resolvido_em"] or item["criado_em"]) if item["resolvido"] else None,
        "resolvido_por_id": item["resolvido_por_id"],
    } for item in comentarios_revisao], "criado_em")


@transaction.atomic
def importar_publicacoes(dados):
    from .models import Avaliacao, Categoria, Comentario, ComentarioRevisao, HistoricoQuiz, Leitor, OpcaoQuiz, PerguntaQuiz
    from .models import Publicacao, Revisao, Tag
    from .models import ConfiguracaoSite, DestaqueHome

    if dados.get("formato") != "ownpaper-publicacoes-v1":
        raise ValidationError("Formato de publicações desconhecido.")
    modelos = [Categoria, Tag, PerguntaQuiz, OpcaoQuiz, Publicacao, Revisao, Leitor, Comentario, Avaliacao, ComentarioRevisao, HistoricoQuiz]
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            for modelo in modelos:
                tabela = connection.ops.quote_name(modelo._meta.db_table)
                cursor.execute(f"LOCK TABLE {tabela} IN SHARE ROW EXCLUSIVE MODE")
    if any(modelo.objects.exists() for modelo in modelos):
        raise ValidationError("O destino já contém publicações, taxonomias, quiz, revisões ou leitores.")

    Categoria.objects.bulk_create([Categoria(**item) for item in dados["categorias"]], batch_size=500)
    Tag.objects.bulk_create([Tag(**item) for item in dados["tags"]], batch_size=500)
    _criar_historico(Leitor, [{
        "id": item["id"], "nome": item["nome"] or item["username"], "username_legado": item["username"],
        "email": item["email"], "orcid": item["orcid"], "email_verificado_em": item["verificado_em"],
        "criado_em": item["criado_em"],
    } for item in dados.get("leitores", [])], "criado_em")
    for registro in dados["quiz"]:
        campos = dict(registro)
        tags = campos.pop("tags")
        opcoes = campos.pop("opcoes")
        datas = {chave: parse_datetime(campos.pop(chave)) for chave in ("criada_em", "atualizada_em")}
        pergunta = PerguntaQuiz.objects.create(**campos)
        pergunta.tags.set(tags)
        OpcaoQuiz.objects.bulk_create([OpcaoQuiz(pergunta=pergunta, **item) for item in opcoes])
        PerguntaQuiz.objects.filter(pk=pergunta.pk).update(**datas)

    for registro in dados["publicacoes"]:
        campos = dict(registro)
        atual = campos.pop("atual")
        publicada = campos.pop("publica")
        revisoes = campos.pop("revisoes")
        comentarios = campos.pop("comentarios", [])
        avaliacoes = campos.pop("avaliacoes", [])
        comentarios_revisao = campos.pop("comentarios_revisao", [])
        atualizada_em = campos.pop("atualizada_em")
        publicacao = Publicacao.objects.create(**campos)
        publicacao.versao_atual = _salvar_versao_publicacao(publicacao, atual)
        if publicada is not None:
            publicacao.versao_publica = (
                publicacao.versao_atual if publicada == atual else _salvar_versao_publicacao(publicacao, publicada)
            )
        publicacao.save(update_fields=["versao_atual", "versao_publica"])
        Revisao.objects.bulk_create([Revisao(versao=publicacao.versao_atual, **item) for item in revisoes])
        _salvar_interacoes(publicacao, comentarios, avaliacoes, comentarios_revisao, revisoes)
        if atualizada_em:
            Publicacao.objects.filter(pk=publicacao.pk).update(atualizada_em=parse_datetime(atualizada_em))

    historico_quiz = dados.get("quiz_historico", [])
    if any(item["tipo"] not in HistoricoQuiz.Tipo.values for item in historico_quiz):
        raise ValidationError("Tipo de registro do histórico de quiz desconhecido.")
    HistoricoQuiz.objects.bulk_create([HistoricoQuiz(**item) for item in historico_quiz], batch_size=500)

    if dados.get("itens_home"):
        config, _ = ConfiguracaoSite.objects.get_or_create(pk=1)
        for dado in dados["itens_home"]:
            item = DestaqueHome(configuracao=config, **dado)
            item.full_clean()
            item.save()

    with connection.cursor() as cursor:
        for sql in connection.ops.sequence_reset_sql(no_style(), modelos):
            cursor.execute(sql)
    return len(dados["publicacoes"])
