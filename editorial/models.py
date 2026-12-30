from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator, URLValidator
from django.db import models
from django.db.models.functions import Lower
from django.urls import reverse

from config.color_palette import COR_PRIMARIA_PADRAO, COR_SECUNDARIA_PADRAO

from . import padroes_site

validar_cor_hex = RegexValidator(r"\A#[0-9a-fA-F]{6}\Z", "Informe uma cor no formato #RRGGBB.")


class PerfilPainel(models.Model):
    usuario = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="painel_perfil",
    )
    pode_publicar_direto = models.BooleanField(default=False)
    email_monitoramento_respostas = models.EmailField(blank=True)
    primeiro_acesso_pendente = models.BooleanField(default=False)
    codigo_recuperacao_hash = models.CharField(max_length=128, blank=True, db_default="")
    termos_painel_versao = models.CharField(max_length=40, blank=True)
    aceitou_termos_painel_em = models.DateTimeField(null=True, blank=True)
    aceitou_termos_painel_ip = models.CharField(max_length=64, blank=True)
    aceitou_termos_painel_user_agent = models.CharField(max_length=255, blank=True)

    def aceitou_termos_atuais(self):
        return bool(
            self.aceitou_termos_painel_em
            and self.termos_painel_versao == settings.OWNPAPER_PANEL_TERMS_VERSION
        )


class Autor(models.Model):
    class Identificacao(models.TextChoices):
        NOME = "nome", "Nome"
        USERNAME = "username", "Nome de usuário"
        AMBOS = "ambos", "Nome e nome de usuário"

    usuario = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="perfil_autor",
        null=True,
        blank=True,
    )
    leitor = models.OneToOneField("Leitor", on_delete=models.SET_NULL, null=True, blank=True, related_name="autor")
    slug = models.SlugField(max_length=80, unique=True)
    nome_completo = models.CharField(max_length=255)
    nome_exibicao = models.CharField(max_length=255, blank=True)
    identificacao_publica = models.CharField(
        max_length=8, choices=Identificacao.choices, default=Identificacao.NOME,
    )
    mini_bio = models.TextField(blank=True)
    foto = models.ForeignKey("ArquivoMidia", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    orcid = models.CharField(max_length=19, blank=True)
    exibir_orcid = models.BooleanField(default=False, db_default=False)
    email = models.EmailField(blank=True)
    instagram = models.CharField(max_length=255, blank=True)
    mastodon = models.URLField(blank=True)
    lattes_url = models.URLField(blank=True)
    ficha_liberada = models.BooleanField(default=False, db_default=False)
    ficha_publicada_em = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["nome_completo", "pk"]
        constraints = [models.UniqueConstraint(Lower("slug"), name="editorial_autor_slug_ci")]

    @property
    def assinatura_publica(self):
        nome = self.nome_exibicao or self.nome_completo
        username = self.usuario.username if self.usuario_id else (self.leitor.nome_usuario if self.leitor_id else "")
        username = username or self.slug
        if self.identificacao_publica == self.Identificacao.USERNAME:
            return f"@{username}"
        if self.identificacao_publica == self.Identificacao.AMBOS:
            return f"{nome} (@{username})"
        return nome

    @property
    def orcid_publico(self):
        if self.leitor_id:
            return (self.leitor.orcid or self.orcid) if self.leitor.exibir_orcid else ""
        return self.orcid if self.exibir_orcid else ""

    @property
    def tem_ficha_publica(self):
        return not self.leitor_id or (self.ficha_liberada and self.ficha_publicada_em is not None)

    @property
    def instagram_publico(self):
        return self.instagram if self.instagram.startswith(("https://", "http://")) else ""

    def get_absolute_url(self):
        return reverse("editorial:autor", args=[self.slug])

    def __str__(self):
        return self.assinatura_publica


class Taxonomia(models.Model):
    class Situacao(models.TextChoices):
        PENDENTE = "pendente", "Pendente"
        APROVADA = "aprovada", "Aprovada"
        REJEITADA = "rejeitada", "Rejeitada"

    criada_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    situacao = models.CharField(max_length=12, choices=Situacao.choices, default=Situacao.APROVADA, db_index=True)
    nome = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True)
    descricao = models.TextField(blank=True)

    class Meta:
        abstract = True
        ordering = ["nome", "pk"]

    def __str__(self):
        return self.nome


class Categoria(Taxonomia):
    def get_absolute_url(self):
        return reverse("editorial:categoria", args=[self.slug])


class Tag(Taxonomia):
    def get_absolute_url(self):
        return reverse("editorial:tag", args=[self.slug])


class Publicacao(models.Model):
    class Estado(models.TextChoices):
        RASCUNHO = "rascunho", "Rascunho"
        EM_REVISAO = "em_revisao", "Em revisão"
        AJUSTES = "ajustes", "Ajustes solicitados"
        REJEITADA = "rejeitada", "Rejeitada"
        APROVADA = "aprovada", "Aprovada"
        AGENDADA = "agendada", "Agendada"
        PUBLICADA = "publicada", "Publicada"

    slug = models.SlugField(max_length=255, allow_unicode=True, unique=True)
    responsavel = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="publicacoes_nativas",
    )
    estado = models.CharField(max_length=16, choices=Estado.choices, default=Estado.RASCUNHO, db_index=True)
    versao_atual = models.ForeignKey(
        "VersaoPublicacao", on_delete=models.SET_NULL, null=True, related_name="+",
    )
    versao_publica = models.ForeignKey(
        "VersaoPublicacao", on_delete=models.SET_NULL, null=True, related_name="+",
    )
    publicada_em = models.DateTimeField(null=True, db_index=True)
    atualizada_publicamente_em = models.DateTimeField(null=True, blank=True)
    programada_para = models.DateTimeField(null=True, db_index=True)
    atualizada_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-atualizada_em", "-pk"]

    def get_absolute_url(self):
        return reverse("editorial:publicacao", args=[self.slug])

    @property
    def data_exibida(self):
        if self.versao_publica_id:
            return self.versao_publica.data_editorial or self.publicada_em
        return self.publicada_em

    def __str__(self):
        return self.slug


class VersaoPublicacao(models.Model):
    publicacao = models.ForeignKey(Publicacao, on_delete=models.CASCADE, related_name="versoes")
    criada_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    criada_em = models.DateTimeField(auto_now_add=True)
    data_editorial = models.DateField(null=True, blank=True)
    palavras_chave = models.CharField(max_length=500, blank=True)
    titulo = models.CharField(max_length=255)
    subtitulo = models.CharField(max_length=255, blank=True)
    resumo = models.TextField(blank=True)
    corpo = models.TextField()
    seo_titulo = models.CharField(max_length=255, blank=True)
    seo_descricao = models.TextField(blank=True)
    autor = models.ForeignKey(Autor, on_delete=models.PROTECT, null=True, blank=True)
    categoria = models.ForeignKey(Categoria, on_delete=models.PROTECT, null=True, blank=True)
    tags = models.ManyToManyField(Tag, blank=True)
    imagem_capa = models.ForeignKey("ArquivoMidia", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    anexos = models.ManyToManyField("ArquivoMidia", blank=True)
    comentarios_habilitados = models.BooleanField("Aceitar comentários", default=True)
    quiz_habilitado = models.BooleanField("Habilitar quiz", default=False)
    perguntas = models.ManyToManyField("PerguntaQuiz", blank=True)
    complementos = models.JSONField(default=list, blank=True)
    idiomas = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-pk"]

    def __str__(self):
        return self.titulo

    @property
    def assinaturas(self):
        autores = [self.autor] if self.autor_id else []
        autores += [
            item.autor for item in self.coautorias.all()
            if item.autor_id != self.autor_id and item.estado == Coautoria.Estado.CONFIRMADA
        ]
        return autores


class Coautoria(models.Model):
    class Estado(models.TextChoices):
        PENDENTE = "pendente", "Pendente"
        CONFIRMADA = "confirmada", "Confirmada"
        REJEITADA = "rejeitada", "Rejeitada"

    versao = models.ForeignKey(VersaoPublicacao, on_delete=models.CASCADE, related_name="coautorias")
    autor = models.ForeignKey(Autor, on_delete=models.PROTECT)
    ordem = models.PositiveIntegerField(default=0)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.PENDENTE)
    aceite_explicito = models.BooleanField(default=False, db_default=False)
    atribuida_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    decidida_em = models.DateTimeField(null=True, blank=True)
    decidida_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["versao", "autor"], name="editorial_autoria_versao_autor"),
        ]
        ordering = ["ordem", "pk"]


class Revisao(models.Model):
    class Decisao(models.TextChoices):
        PENDENTE = "pendente", "Pendente"
        APROVAR = "aprovar", "Aprovar"
        AJUSTES = "ajustes", "Solicitar ajustes"
        REJEITAR = "rejeitar", "Rejeitar"

    versao = models.ForeignKey(VersaoPublicacao, on_delete=models.CASCADE, related_name="revisoes")
    revisor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="revisoes_nativas")
    atribuido_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    decisao = models.CharField(max_length=12, choices=Decisao.choices, default=Decisao.PENDENTE)
    observacoes = models.TextField(blank=True)
    concluida_em = models.DateTimeField(null=True)

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(fields=["versao", "revisor"], name="editorial_revisao_versao_revisor"),
        ]


class EventoEditorial(models.Model):
    class Acao(models.TextChoices):
        RASCUNHO = "salvou_rascunho", "Salvou rascunho"
        SOLICITOU = "solicitou_revisao", "Solicitou revisão"
        ATRIBUIU = "atribuiu_revisor", "Atribuiu revisor"
        APROVOU = "revisao_aprovar", "Aprovou a versão"
        AJUSTES = "revisao_ajustes", "Solicitou ajustes"
        REJEITOU = "revisao_rejeitar", "Rejeitou a versão"
        AGENDOU = "agendou", "Agendou publicação"
        PUBLICOU = "publicou", "Publicou a versão"
        RETIROU = "despublicou", "Retirou do ar"
        AUTORIA_CONFIRMADA = "autoria_confirmada", "Confirmou a autoria"
        AUTORIA_REJEITADA = "autoria_rejeitada", "Recusou a autoria"
        COMENTARIO = "comentario_de_revisao", "Comentou a revisão"
        RESOLUCAO = "resolveu_comentario", "Resolveu um comentário"

    publicacao = models.ForeignKey(Publicacao, on_delete=models.CASCADE, related_name="eventos")
    versao = models.ForeignKey(VersaoPublicacao, on_delete=models.PROTECT)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    acao = models.CharField(max_length=40, choices=Acao.choices)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]


class RegistroIndexador(models.Model):
    titulo = models.CharField("título da obra", max_length=500)
    slug = models.SlugField(max_length=255, unique=True)
    ano_publicacao = models.CharField("ano de publicação", max_length=20, blank=True)
    dados_editoriais = models.TextField(blank=True)
    resumo = models.TextField(blank=True)
    palavras_chave = models.CharField(max_length=500, blank=True)
    doi = models.CharField("DOI", max_length=255, blank=True)
    url_acesso = models.URLField("link de acesso", max_length=2000, blank=True)
    ativo = models.BooleanField(default=True)
    criado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["titulo", "pk"]
        constraints = [
            models.UniqueConstraint(
                Lower("doi"), condition=~models.Q(doi=""), name="editorial_indexador_doi_ci",
            ),
        ]

    def get_absolute_url(self):
        return reverse("editorial:indexador_registro", args=[settings.OWNPAPER_INDEXADOR_SLUG, self.slug])

    def __str__(self):
        return self.titulo


class AutorRegistro(models.Model):
    registro = models.ForeignKey(RegistroIndexador, on_delete=models.CASCADE, related_name="autores")
    nome = models.CharField(max_length=1000)
    orcid = models.CharField("ORCID", max_length=19, blank=True)
    ordem = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["ordem", "pk"]


class ImportacaoIndexador(models.Model):
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    criado_em = models.DateTimeField(auto_now_add=True)
    criados = models.PositiveIntegerField(default=0)
    atualizados = models.PositiveIntegerField(default=0)
    ignorados = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-pk"]


class AuditLog(models.Model):
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    usuario_id_ref = models.PositiveIntegerField(null=True, db_index=True)
    usuario_email = models.EmailField(blank=True)
    usuario_username = models.CharField(max_length=150, blank=True)
    acao = models.CharField(max_length=80, db_index=True)
    alvo_tipo = models.CharField(max_length=120, blank=True)
    alvo_id = models.CharField(max_length=64, blank=True)
    alvo_repr = models.CharField(max_length=255, blank=True)
    ip = models.CharField(max_length=64, blank=True)
    detalhes = models.TextField(blank=True)
    criado_em = models.DateTimeField(db_index=True)
    sequencia = models.PositiveBigIntegerField(unique=True)
    hash_anterior = models.CharField(max_length=64, blank=True)
    hash_registro = models.CharField(max_length=64)
    assinado_em = models.DateTimeField()

    class Meta:
        ordering = ["-sequencia"]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Logs de auditoria não podem ser alterados.")
        super().save(*args, **kwargs, force_insert=True)

    def delete(self, *args, **kwargs):
        raise ValidationError("Logs de auditoria não podem ser removidos.")


class CabecaAuditoria(models.Model):
    sequencia = models.PositiveBigIntegerField(default=0)
    hash_registro = models.CharField(max_length=64, blank=True)


class PaginaInstitucional(models.Model):
    caminho = models.CharField("endereço", max_length=255, unique=True)
    versao_atual = models.ForeignKey("VersaoInstitucional", on_delete=models.SET_NULL, null=True, related_name="+")
    versao_publica = models.ForeignKey("VersaoInstitucional", on_delete=models.SET_NULL, null=True, related_name="+")
    atualizada_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["caminho"]

    def get_absolute_url(self):
        return reverse("editorial:institucional", args=[self.caminho])

    def __str__(self):
        return "/" + self.caminho + "/"


class VersaoInstitucional(models.Model):
    pagina = models.ForeignKey(PaginaInstitucional, on_delete=models.CASCADE, related_name="versoes")
    criada_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    criada_em = models.DateTimeField(auto_now_add=True)
    titulo = models.CharField("título", max_length=255)
    resumo = models.TextField(blank=True)
    corpo = models.TextField("conteúdo", blank=True)
    imagem_capa = models.ForeignKey("ArquivoMidia", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    seo_titulo = models.CharField("título para buscadores", max_length=255, blank=True)
    seo_descricao = models.TextField("descrição para buscadores", blank=True)


class ArquivoMidia(models.Model):
    class Tipo(models.TextChoices):
        IMAGEM = "imagem", "Imagem"
        DOCUMENTO = "documento", "Documento PDF"
        VIDEO = "video", "Vídeo"

    class Situacao(models.TextChoices):
        PENDENTE = "pendente", "Pendente"
        APROVADA = "aprovada", "Aprovada"
        REJEITADA = "rejeitada", "Rejeitada"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    titulo = models.CharField(max_length=255)
    tipo = models.CharField(max_length=12, choices=Tipo.choices)
    situacao = models.CharField(max_length=12, choices=Situacao.choices, default=Situacao.PENDENTE, db_index=True)
    confidencial = models.BooleanField(default=False)
    nome_arquivo = models.CharField(max_length=100, unique=True)
    content_type = models.CharField(max_length=127)
    tamanho = models.PositiveBigIntegerField()
    sha256 = models.CharField(max_length=64)
    autor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    enviada_em = models.DateTimeField(auto_now_add=True)
    decidida_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    decidida_em = models.DateTimeField(null=True)
    observacao = models.TextField(blank=True)

    class Meta:
        ordering = ["-enviada_em", "pk"]

    def __str__(self):
        return self.titulo


class MensagemContato(models.Model):
    class Status(models.TextChoices):
        NOVA = "nova", "Nova"
        ANDAMENTO = "andamento", "Em andamento"
        RESPONDIDA = "respondida", "Respondida"
        ARQUIVADA = "arquivada", "Arquivada"

    nome = models.CharField(max_length=120)
    email = models.EmailField()
    assunto = models.CharField(max_length=250, blank=True)
    mensagem = models.TextField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.NOVA, db_index=True)
    responsavel = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    criada_em = models.DateTimeField(auto_now_add=True, db_index=True)
    atualizada_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-criada_em", "-pk"]

    def __str__(self):
        return f"Contato {self.pk}"


class ContadorFormulario(models.Model):
    chave = models.CharField(max_length=64)
    periodo = models.PositiveBigIntegerField()
    tentativas = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["chave", "periodo"], name="editorial_contador_chave_periodo"),
        ]
        indexes = [models.Index(fields=["periodo"])]


class EmailFila(models.Model):
    class Estado(models.TextChoices):
        PENDENTE = "pendente", "Pendente"
        ENVIANDO = "enviando", "Enviando"
        ENVIADO = "enviado", "Enviado"
        FALHOU = "falhou", "Falhou"
        CANCELADO = "cancelado", "Cancelado"

    campanha = models.ForeignKey("CampanhaNewsletter", on_delete=models.SET_NULL, null=True, related_name="envios")
    inscrito = models.ForeignKey("InscritoNewsletter", on_delete=models.SET_NULL, null=True)
    destinatario = models.EmailField()
    assunto = models.CharField(max_length=255)
    texto = models.TextField()
    html = models.TextField(blank=True)
    copia = models.EmailField(blank=True)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.PENDENTE, db_index=True)
    criado_em = models.DateTimeField(auto_now_add=True)
    tentado_em = models.DateTimeField(null=True)
    expira_em = models.DateTimeField(null=True, db_index=True)
    erro = models.CharField(max_length=120, blank=True)

    class Meta:
        ordering = ["pk"]


class SugestaoSEO(models.Model):
    class Estado(models.TextChoices):
        PENDENTE = "pendente", "Na fila"
        EXECUTANDO = "executando", "Gerando sugestões"
        CONCLUIDA = "concluida", "Concluída"
        FALHOU = "falhou", "Indisponível"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.PENDENTE, db_index=True)
    entrada = models.JSONField(default=dict, blank=True)
    resultado = models.JSONField(default=dict, blank=True)
    criada_em = models.DateTimeField(auto_now_add=True, db_index=True)
    iniciada_em = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["estado"], condition=models.Q(estado="executando"), name="editorial_seo_uma_execucao"),
            models.UniqueConstraint(fields=["usuario"], condition=models.Q(estado__in=["pendente", "executando"]),
                                    name="editorial_seo_uma_por_usuario"),
        ]


class InteracaoContato(models.Model):
    class Tipo(models.TextChoices):
        ATRIBUICAO = "atribuicao", "Atribuição"
        STATUS = "status", "Alteração de status"
        RESPOSTA = "resposta", "Resposta"
        ENCAMINHAMENTO = "encaminhamento", "Encaminhamento"

    mensagem = models.ForeignKey(MensagemContato, on_delete=models.CASCADE, related_name="interacoes")
    tipo = models.CharField(max_length=16, choices=Tipo.choices)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    detalhes = models.TextField(blank=True)
    envio = models.OneToOneField(EmailFila, on_delete=models.SET_NULL, null=True, related_name="contato")
    idempotencia = models.UUIDField()
    criada_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["mensagem", "usuario", "idempotencia"], name="editorial_contato_interacao_unica",
            ),
        ]


class InscritoNewsletter(models.Model):
    email = models.EmailField(unique=True)
    ativo = models.BooleanField(default=False, db_index=True)
    consentimento = models.BooleanField(default=False)
    origem = models.CharField(max_length=100, blank=True)
    revisao = models.UUIDField(default=uuid4, editable=False)
    confirmado_em = models.DateTimeField(null=True)
    criado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-criado_em", "-pk"]
        constraints = [
            models.UniqueConstraint(Lower("email"), name="editorial_newsletter_email_ci"),
        ]


class EventoNewsletter(models.Model):
    inscrito = models.ForeignKey(InscritoNewsletter, on_delete=models.CASCADE, related_name="eventos")
    tipo = models.CharField(max_length=40)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]


class CampanhaNewsletter(models.Model):
    chave = models.UUIDField(default=uuid4, unique=True, editable=False)
    titulo = models.CharField(max_length=150)
    assunto = models.CharField(max_length=255)
    corpo = models.TextField()
    origem = models.CharField(max_length=100, blank=True)
    responsavel = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    criada_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]

    def __str__(self):
        return self.titulo


class Leitor(models.Model):
    usuario = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="perfil_leitor",
    )
    email = models.EmailField(unique=True)
    nome = models.CharField(max_length=150)
    nome_usuario = models.CharField(max_length=150, blank=True, db_default="", db_index=True)
    username_legado = models.SlugField(max_length=80, blank=True)
    orcid = models.CharField(max_length=19, blank=True)
    exibir_orcid = models.BooleanField(default=False, db_default=False)
    orcid_busca_coautoria = models.BooleanField(default=False, db_default=False)
    email_verificado_em = models.DateTimeField()
    ativo = models.BooleanField(default=True)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(Lower("email"), name="editorial_leitor_email_ci"),
            models.UniqueConstraint(
                Lower("nome_usuario"), condition=~models.Q(nome_usuario=""), name="editorial_leitor_nome_usuario_ci",
            ),
        ]

    @property
    def nome_publico(self):
        return self.nome_usuario or self.nome

    @property
    def orcid_autoria(self):
        return self.orcid or getattr(getattr(self, "autor", None), "orcid", "")


class IdentidadeLeitor(models.Model):
    leitor = models.ForeignKey(Leitor, on_delete=models.CASCADE, related_name="identidades_externas")
    provedor = models.CharField(max_length=16)
    sujeito = models.CharField(max_length=255)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["provedor", "sujeito"], name="editorial_identidade_leitor_unica"),
        ]


class AcessoLeitor(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    email = models.EmailField()
    nome_sugerido = models.CharField(max_length=150, blank=True)
    codigo_hash = models.CharField(max_length=64)
    tentativas = models.PositiveSmallIntegerField(default=0)
    expira_em = models.DateTimeField(db_index=True)
    usado_em = models.DateTimeField(null=True)


class Comentario(models.Model):
    class Estado(models.TextChoices):
        PENDENTE = "pendente", "Pendente"
        APROVADO = "aprovado", "Aprovado"
        RECUSADO = "recusado", "Recusado"

    publicacao = models.ForeignKey(Publicacao, on_delete=models.CASCADE, related_name="comentarios")
    autor = models.ForeignKey(Leitor, on_delete=models.SET_NULL, null=True)
    resposta_a = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, related_name="respostas")
    texto = models.TextField()
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.PENDENTE, db_index=True)
    criado_em = models.DateTimeField(auto_now_add=True)
    moderado_em = models.DateTimeField(null=True)
    moderado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    sinalizado_conteudo = models.BooleanField(default=False)
    editado_moderacao_em = models.DateTimeField(null=True)

    class Meta:
        ordering = ["criado_em", "pk"]


class Avaliacao(models.Model):
    publicacao = models.ForeignKey(Publicacao, on_delete=models.CASCADE, related_name="avaliacoes")
    autor = models.ForeignKey(Leitor, on_delete=models.SET_NULL, null=True)
    nota = models.PositiveSmallIntegerField()
    criada_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["publicacao", "autor"], name="editorial_avaliacao_leitor_pub"),
            models.CheckConstraint(
                condition=models.Q(nota__lte=10) & (models.Q(nota__gte=2) | models.Q(autor__isnull=True, nota=1)),
                name="editorial_avaliacao_nota",
            ),
        ]


class Submissao(models.Model):
    class Estado(models.TextChoices):
        RECEBIDA = "recebida", "Recebida"
        TRIAGEM = "triagem", "Em triagem"
        AJUSTES = "ajustes", "Ajustes solicitados"
        ACEITA = "aceita", "Aceita"
        REJEITADA = "rejeitada", "Rejeitada"
        CONVERTIDA = "convertida", "Convertida em publicação"

    leitor = models.ForeignKey(Leitor, on_delete=models.SET_NULL, null=True)
    arquivo = models.OneToOneField(ArquivoMidia, on_delete=models.PROTECT)
    titulo = models.CharField(max_length=255)
    resumo = models.TextField(blank=True)
    mensagem = models.TextField(blank=True)
    orcid = models.CharField(max_length=19, blank=True)
    orcid_publicacao_obrigatorio = models.BooleanField(default=False, db_default=False)
    orcid_coautores_obrigatorio = models.BooleanField(default=False, db_default=False)
    revisao_pares_automatica = models.BooleanField(default=False, db_default=False)
    revisao_cega = models.BooleanField(default=False, db_default=False)
    vinculo_autoria_obrigatorio = models.BooleanField(default=False, db_default=False)
    token = models.UUIDField(default=uuid4, unique=True, editable=False)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.RECEBIDA, db_index=True)
    nome_publico = models.CharField(max_length=255, blank=True)
    mini_bio = models.TextField(blank=True)
    texto_final = models.TextField(blank=True)
    publicacao = models.OneToOneField(Publicacao, on_delete=models.SET_NULL, null=True)
    decidida_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    observacao = models.TextField(blank=True)
    criada_em = models.DateTimeField(auto_now_add=True)
    atualizada_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-criada_em", "-pk"]

    def __str__(self):
        return self.titulo


class ArquivoSubmissao(models.Model):
    class Tipo(models.TextChoices):
        REVISAO = "revisao", "Revisão da equipe editorial"
        AUTOR = "autor", "Versão atualizada pelo autor"
        IMAGEM = "imagem", "Imagem da proposta"

    submissao = models.ForeignKey(Submissao, on_delete=models.CASCADE, related_name="arquivos_adicionais")
    arquivo = models.OneToOneField(ArquivoMidia, on_delete=models.PROTECT)
    tipo = models.CharField(max_length=8, choices=Tipo.choices)
    envio = models.ForeignKey(EmailFila, on_delete=models.SET_NULL, blank=True, null=True, related_name="arquivos_submissao")
    usar_na_materia = models.BooleanField(blank=True, null=True)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]


class CoautoriaSubmissao(models.Model):
    submissao = models.ForeignKey(Submissao, on_delete=models.CASCADE, related_name="coautorias")
    leitor = models.ForeignKey(Leitor, on_delete=models.SET_NULL, null=True, related_name="convites_autoria")
    estado = models.CharField(max_length=12, choices=Coautoria.Estado.choices, default=Coautoria.Estado.PENDENTE)
    orcid = models.CharField(max_length=19, blank=True, db_default="")
    ordem = models.PositiveIntegerField()
    decidida_em = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["ordem", "pk"]
        constraints = [models.UniqueConstraint(fields=["submissao", "leitor"], name="editorial_coautor_por_proposta")]


class VersaoCegaSubmissao(models.Model):
    submissao = models.ForeignKey(Submissao, on_delete=models.CASCADE, related_name="versoes_cegas")
    original = models.OneToOneField(ArquivoMidia, on_delete=models.CASCADE, related_name="+")
    arquivo = models.OneToOneField(ArquivoMidia, on_delete=models.PROTECT, related_name="+")


class RodadaRevisaoSubmissao(models.Model):
    submissao = models.ForeignKey(Submissao, on_delete=models.CASCADE, related_name="rodadas_revisao")
    manuscrito = models.ForeignKey(ArquivoMidia, on_delete=models.PROTECT, related_name="+")
    criada_em = models.DateTimeField(auto_now_add=True)
    encerrada_em = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-pk"]
        constraints = [models.UniqueConstraint(fields=["submissao"], condition=models.Q(encerrada_em__isnull=True),
                                               name="editorial_submissao_rodada_ativa")]


class ParecerSubmissao(models.Model):
    rodada = models.ForeignKey(RodadaRevisaoSubmissao, on_delete=models.CASCADE, related_name="pareceres")
    revisor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="pareceres_submissoes")
    estado = models.CharField(max_length=12, blank=True, choices=[
        (estado, estado.label) for estado in (Submissao.Estado.ACEITA, Submissao.Estado.AJUSTES, Submissao.Estado.REJEITADA)
    ])
    observacao = models.TextField(blank=True)
    arquivo = models.ForeignKey(ArquivoMidia, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    decidida_em = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["pk"]
        constraints = [models.UniqueConstraint(fields=["rodada", "revisor"], name="editorial_parecer_revisor_rodada")]


class PerguntaQuiz(models.Model):
    class Estado(models.TextChoices):
        PENDENTE = "pendente", "Pendente"
        APROVADA = "aprovada", "Aprovada"
        REJEITADA = "rejeitada", "Rejeitada"

    enunciado = models.CharField(max_length=500)
    explicacao = models.TextField(blank=True)
    categoria = models.ForeignKey(Categoria, on_delete=models.SET_NULL, null=True, blank=True)
    tags = models.ManyToManyField(Tag, blank=True)
    exigir_todas_corretas = models.BooleanField(default=True)
    ativa = models.BooleanField(default=True, db_index=True)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.PENDENTE, db_index=True)
    criada_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    decidida_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    decidida_em = models.DateTimeField(null=True)
    criada_em = models.DateTimeField(auto_now_add=True)
    atualizada_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-atualizada_em", "-pk"]

    def __str__(self):
        return f"#{self.pk} · {self.enunciado}"


class OpcaoQuiz(models.Model):
    pergunta = models.ForeignKey(PerguntaQuiz, on_delete=models.CASCADE, related_name="opcoes")
    texto = models.CharField(max_length=500)
    correta = models.BooleanField(default=False)
    ordem = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["ordem", "pk"]


class SessaoQuiz(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    publicacao = models.ForeignKey(Publicacao, on_delete=models.SET_NULL, null=True)
    leitor = models.ForeignKey(Leitor, on_delete=models.SET_NULL, null=True)
    navegador = models.UUIDField(null=True)
    titulo = models.CharField(max_length=255)
    questoes = models.JSONField(default=list)
    proxima = models.PositiveIntegerField(default=0)
    criada_em = models.DateTimeField(auto_now_add=True)
    finalizada_em = models.DateTimeField(null=True)


class RespostaQuiz(models.Model):
    sessao = models.ForeignKey(SessaoQuiz, on_delete=models.CASCADE, related_name="respostas")
    pergunta = models.ForeignKey(PerguntaQuiz, on_delete=models.SET_NULL, null=True, blank=True)
    indice = models.PositiveIntegerField()
    marcadas = models.JSONField(default=list)
    correta = models.BooleanField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["sessao", "indice"], name="editorial_quiz_resposta_unica"),
        ]
        ordering = ["indice"]


class HistoricoQuiz(models.Model):
    class Tipo(models.TextChoices):
        SESSAO = "sessao", "Sessão de estudo"
        RESPOSTA = "resposta", "Resposta a uma pergunta"
        DUVIDA = "duvida", "Dúvida do leitor"

    tipo = models.CharField(max_length=8, choices=Tipo.choices)
    id_legado = models.PositiveBigIntegerField()
    leitor = models.ForeignKey(Leitor, on_delete=models.SET_NULL, null=True, related_name="historico_quiz")
    publicacao = models.ForeignKey(Publicacao, on_delete=models.SET_NULL, null=True)
    pergunta = models.ForeignKey(PerguntaQuiz, on_delete=models.SET_NULL, null=True)
    registrado_em = models.DateTimeField()
    dados = models.JSONField(default=dict)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["tipo", "id_legado"], name="editorial_historico_quiz_legado")]
        ordering = ["-registrado_em", "pk"]


class Backup(models.Model):
    class Situacao(models.TextChoices):
        PENDENTE = "pendente", "Pendente"
        EXECUTANDO = "executando", "Executando"
        CONCLUIDO = "concluido", "Concluído"
        FALHOU = "falhou", "Falhou"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    inclui_midia = models.BooleanField(default=True)
    data_agendada = models.DateField(null=True, unique=True)
    situacao = models.CharField(max_length=12, choices=Situacao.choices, default=Situacao.PENDENTE, db_index=True)
    solicitante = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    tamanho = models.PositiveBigIntegerField(default=0)
    sha256 = models.CharField(max_length=64, blank=True)
    copia_externa = models.BooleanField(default=False)
    erro = models.CharField(max_length=180, blank=True)
    criado_em = models.DateTimeField(auto_now_add=True)
    concluido_em = models.DateTimeField(null=True)

    class Meta:
        ordering = ["-criado_em", "-pk"]

    @property
    def nome_arquivo(self):
        return f"ownpaper-{self.pk}.zip"

    def __str__(self):
        return str(self.pk)


class ConfiguracaoSite(models.Model):
    class Pares(models.TextChoices):
        MANUAL = "manual", "Atribuição manual"
        SORTEIO = "sorteio", "Sorteio pelo painel"
        AUTOMATICO = "automatico", "Sorteio automático no recebimento"

    class Tema(models.TextChoices):
        CLARO = "claro", "Claro"
        ESCURO = "escuro", "Escuro"
        SISTEMA = "sistema", "Preferência do dispositivo"

    class PapelPDF(models.TextChoices):
        A4 = "a4", "A4"
        CARTA = "letter", "Carta"

    class OrientacaoPDF(models.TextChoices):
        RETRATO = "portrait", "Retrato"
        PAISAGEM = "landscape", "Paisagem"

    class FontePDF(models.TextChoices):
        SERIFADA = "Times-Roman", "Serifada"
        SEM_SERIFA = "Helvetica", "Sem serifa"

    nome_site = models.CharField(max_length=150, blank=True)
    titulo_home = models.CharField(max_length=255, blank=True)
    introducao_home = models.TextField(blank=True)
    descricao_seo = models.CharField(max_length=300, blank=True, default=padroes_site.DESCRICAO_OWNPAPER)
    rodape = models.TextField(blank=True)
    home_quantidade = models.PositiveSmallIntegerField(default=12)
    home_recentes = models.BooleanField("Mostrar últimas publicações", default=True)
    home_recentes_titulo = models.CharField("Título de últimas publicações", max_length=255, default="Últimas publicações", blank=True)
    home_itens_por_pagina = models.PositiveSmallIntegerField("Últimas publicações por página", default=10)
    home_carrossel = models.BooleanField("Mostrar carrossel", default=True)
    home_carrossel_titulo = models.CharField("Título do carrossel", max_length=255, default="Publicações em destaque", blank=True)
    home_carrossel_quantidade = models.PositiveSmallIntegerField("Itens no carrossel", default=3)
    home_carrossel_intervalo = models.PositiveSmallIntegerField("Segundos entre slides", default=5)
    home_destaques = models.BooleanField("Mostrar destaques", default=True)
    home_destaques_titulo = models.CharField("Título dos destaques", max_length=255, default="Destaques", blank=True)
    home_destaques_quantidade = models.PositiveSmallIntegerField("Itens nos destaques", default=2)
    paleta_cor_1 = models.CharField("Cor primária", max_length=7, default=COR_PRIMARIA_PADRAO, validators=[validar_cor_hex])
    paleta_cor_2 = models.CharField("Cor secundária", max_length=7, default=COR_SECUNDARIA_PADRAO, validators=[validar_cor_hex])
    tema_padrao_site = models.CharField("Tema padrão", max_length=7, choices=Tema.choices, default=Tema.CLARO)
    pdf_papel = models.CharField("Papel", max_length=6, choices=PapelPDF.choices, default=PapelPDF.A4)
    pdf_orientacao = models.CharField("Orientação", max_length=9, choices=OrientacaoPDF.choices, default=OrientacaoPDF.RETRATO)
    pdf_fonte = models.CharField("Fonte", max_length=11, choices=FontePDF.choices, default=FontePDF.SERIFADA)
    pdf_tamanho_fonte = models.PositiveSmallIntegerField("Tamanho do texto (pt)", default=11,
                                                        validators=[MinValueValidator(9), MaxValueValidator(16)])
    pdf_margem_vertical = models.PositiveSmallIntegerField("Margens superior e inferior (mm)", default=20,
                                                           validators=[MinValueValidator(5), MaxValueValidator(45)])
    pdf_margem_horizontal = models.PositiveSmallIntegerField("Margens laterais (mm)", default=20,
                                                             validators=[MinValueValidator(5), MaxValueValidator(45)])
    logo_publico_claro = models.ForeignKey(
        ArquivoMidia, verbose_name="Logo público no tema claro", related_name="+", blank=True, null=True,
        on_delete=models.SET_NULL, limit_choices_to={"tipo": "imagem", "situacao": "aprovada", "confidencial": False},
    )
    logo_publico_escuro = models.ForeignKey(
        ArquivoMidia, verbose_name="Logo público no tema escuro", related_name="+", blank=True, null=True,
        on_delete=models.SET_NULL, limit_choices_to={"tipo": "imagem", "situacao": "aprovada", "confidencial": False},
    )
    logo_publico_adaptavel = models.ForeignKey(
        ArquivoMidia, verbose_name="Logo com cor automática", related_name="+", blank=True, null=True,
        on_delete=models.SET_NULL, limit_choices_to={"tipo": "imagem", "situacao": "aprovada", "confidencial": False,
                                                    "content_type": "image/png"},
    )
    instagram_publico = models.URLField("URL do Instagram", blank=True, default=padroes_site.INSTAGRAM,
                                      validators=[URLValidator(schemes=["https"])])
    facebook_publico = models.URLField("URL do Facebook", blank=True, default=padroes_site.FACEBOOK,
                                     validators=[URLValidator(schemes=["https"])])
    acao_publica_rotulo = models.CharField("Texto do botão no cabeçalho", max_length=48, blank=True)
    acao_publica_url = models.URLField("URL do botão no cabeçalho", blank=True, validators=[URLValidator(schemes=["https"])])
    acao_publica_no_logo = models.BooleanField("Usar esta URL no logo", default=False)
    paginas_funcionais = models.JSONField(default=dict, blank=True)
    submissoes_orcid_obrigatorio = models.BooleanField(null=True, blank=True)
    submissoes_pares = models.CharField(max_length=10, choices=Pares.choices, default=Pares.MANUAL, db_default=Pares.MANUAL)
    submissoes_revisao_cega = models.BooleanField(default=False, db_default=False)
    modo_manutencao = models.BooleanField(default=False)
    mensagem_manutencao = models.CharField(max_length=250, blank=True)
    apoio_ativo = models.BooleanField(default=True)
    apoio_texto = models.TextField(blank=True)
    apoio_pix_ativo = models.BooleanField("Mostrar Pix no site", default=False)
    apoio_pix = models.CharField(max_length=250, blank=True)
    apoio_pix_codigo = models.CharField("Pix Copia e Cola", max_length=512, blank=True)
    apoio_pix_qr = models.ForeignKey(ArquivoMidia, blank=True, null=True, on_delete=models.SET_NULL, related_name="+")
    apoio_pagseguro = models.URLField(blank=True, default=padroes_site.PAGBANK)
    apoio_pagseguro_ativo = models.BooleanField("Mostrar PagBank no site", default=True)
    apoio_paypal = models.URLField("Link do PayPal", blank=True, default=padroes_site.PAYPAL)
    apoio_paypal_ativo = models.BooleanField("Mostrar PayPal no site", default=True)
    apoio_buymeacoffee = models.URLField("Link do Buy Me a Coffee", blank=True, default=padroes_site.BUY_ME_A_COFFEE)
    apoio_buymeacoffee_ativo = models.BooleanField("Mostrar Buy Me a Coffee no site", default=True)
    apoio_apoiase = models.URLField("Link da APOIA.se", blank=True, default=padroes_site.APOIA_SE)
    apoio_apoiase_ativo = models.BooleanField("Mostrar APOIA.se no site", default=True)
    apoio_kofi = models.URLField("Link do Ko-fi", blank=True, default=padroes_site.KO_FI)
    apoio_kofi_ativo = models.BooleanField("Mostrar Ko-fi no site", default=True)
    apoio_bitcoin = models.CharField(max_length=120, blank=True)
    apoio_bitcoin_ativo = models.BooleanField("Mostrar Bitcoin no site", default=False)
    apoio_ethereum = models.CharField(max_length=120, blank=True)
    apoio_ethereum_ativo = models.BooleanField("Mostrar Ethereum no site", default=False)
    apoio_link = models.URLField(blank=True)
    apoio_link_ativo = models.BooleanField("Mostrar link adicional no site", default=False)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(pk=1), name="editorial_configuracao_unica")]

    def __str__(self):
        return self.nome_site or "Configuração do site"


class DestaqueHome(models.Model):
    class Tipo(models.TextChoices):
        CARROSSEL = "carrossel", "Carrossel"
        DESTAQUE = "destaque", "Destaques"

    configuracao = models.ForeignKey(ConfiguracaoSite, on_delete=models.CASCADE, related_name="itens_home")
    tipo = models.CharField(max_length=9, choices=Tipo.choices)
    publicacao = models.ForeignKey(Publicacao, on_delete=models.CASCADE)
    imagem = models.ForeignKey(ArquivoMidia, verbose_name="Imagem alternativa do carrossel",
                               on_delete=models.SET_NULL, null=True, blank=True)
    ordem = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["ordem", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["configuracao", "tipo", "publicacao"], name="editorial_home_publicacao_por_tipo"),
            models.CheckConstraint(condition=models.Q(tipo="carrossel") | models.Q(imagem__isnull=True),
                                   name="editorial_home_imagem_carrossel"),
        ]


class ItemMenu(models.Model):
    rotulo = models.CharField("rótulo", max_length=100)
    destino = models.CharField("endereço", max_length=500, blank=True)
    pai = models.ForeignKey("self", null=True, blank=True, on_delete=models.CASCADE, related_name="subitens")
    ordem = models.PositiveSmallIntegerField(default=0)
    ativo = models.BooleanField(default=True)

    class Meta:
        ordering = ["ordem", "pk"]

    def __str__(self):
        return self.rotulo


class Redirecionamento(models.Model):
    origem = models.CharField(max_length=255, unique=True)
    destino = models.CharField(max_length=500)
    permanente = models.BooleanField(default=True)

    class Meta:
        ordering = ["origem"]

    def __str__(self):
        return self.origem


class VisitaPublica(models.Model):
    dia = models.DateField(db_index=True)
    caminho = models.CharField(max_length=500)
    visitante = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["dia", "caminho", "visitante"], name="editorial_visita_dia_caminho"),
        ]


class ComentarioRevisao(models.Model):
    versao = models.ForeignKey(VersaoPublicacao, on_delete=models.CASCADE, related_name="comentarios_revisao")
    revisao = models.ForeignKey(Revisao, on_delete=models.SET_NULL, null=True, related_name="comentarios")
    revisor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    trecho = models.TextField(blank=True)
    contexto = models.TextField(blank=True)
    sugestao = models.TextField(blank=True)
    comentario = models.TextField()
    criado_em = models.DateTimeField(auto_now_add=True)
    resolvido_em = models.DateTimeField(null=True)
    resolvido_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")

    class Meta:
        ordering = ["resolvido_em", "-pk"]


class PedidoPrivacidade(models.Model):
    class Tipo(models.TextChoices):
        EXPORTAR = "exportar", "Exportar dados"
        EXCLUIR = "excluir", "Excluir dados da conta pública"

    class Estado(models.TextChoices):
        PENDENTE = "pendente", "Aguardando confirmação"
        CONFIRMADO = "confirmado", "Confirmado"
        CANCELADO = "cancelado", "Cancelado"
        CONCLUIDO = "concluido", "Concluído"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    email = models.EmailField()
    tipo = models.CharField(max_length=10, choices=Tipo.choices)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.PENDENTE, db_index=True)
    criado_em = models.DateTimeField(auto_now_add=True)
    confirmado_em = models.DateTimeField(null=True)
    executar_apos = models.DateTimeField(null=True, db_index=True)
    concluido_em = models.DateTimeField(null=True)

    class Meta:
        ordering = ["-criado_em", "-pk"]

    def __str__(self):
        return str(self.pk)
