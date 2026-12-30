from django import forms
from django.contrib.auth import get_user_model
from django.db.models import Q
from django.utils import timezone

from .html import sanitizar_html
from .models import ArquivoMidia, Autor, Categoria, Coautoria, ComentarioRevisao, PerguntaQuiz, Publicacao, Revisao, Tag, VersaoPublicacao
from .permissoes import GRUPO_REVISOR
from .widgets import EditorTexto


class PublicacaoForm(forms.ModelForm):
    slug = forms.SlugField(
        label="Endereço da publicação", max_length=255, allow_unicode=True,
        help_text="Use letras, números e hífens. O endereço fica fixo depois de salvar.",
    )
    versao = forms.IntegerField(widget=forms.HiddenInput, required=False)
    coautores = forms.ModelMultipleChoiceField(
        label="Coautores", queryset=Autor.objects.none(), required=False,
        help_text="Escolha pessoas com conta vinculada. Cada coautor confirma pessoalmente antes da publicação.",
    )

    class Meta:
        model = VersaoPublicacao
        fields = ["titulo", "subtitulo", "resumo", "corpo", "data_editorial", "palavras_chave", "autor", "categoria", "tags", "seo_titulo", "seo_descricao", "imagem_capa", "anexos", "comentarios_habilitados", "quiz_habilitado", "perguntas"]
        labels = {
            "titulo": "Título",
            "subtitulo": "Subtítulo",
            "corpo": "Corpo do texto",
            "data_editorial": "Data de publicação",
            "palavras_chave": "Palavras-chave",
            "seo_titulo": "Título para buscadores",
            "seo_descricao": "Descrição para buscadores",
        }
        help_texts = {
            "titulo": "Título que aparece na matéria e nas listagens.",
            "subtitulo": "Frase opcional exibida abaixo do título.",
            "resumo": "Apresente a matéria em poucas frases. Aparece antes do texto e pode entrar nas listagens.",
            "corpo": "Escreva o texto completo. Para vincular uma nota ou referência, cadastre o item abaixo e use a barra do editor.",
            "data_editorial": "Deixe em branco para usar o dia em que a matéria entrar no ar. Para uma data futura, agende a publicação.",
            "palavras_chave": "Separe por vírgulas. Exemplo: educação, análise do comportamento, ensino.",
            "autor": "Escolha a pessoa que assina a matéria como autora principal.",
            "categoria": "Escolha uma categoria aprovada em Acervo → Categorias.",
            "tags": "Escolha tags aprovadas em Acervo → Tags. É possível selecionar mais de uma.",
            "seo_titulo": "Título usado nos metadados de busca. Em branco, usa o título da matéria.",
            "seo_descricao": "Escreva uma descrição curta do conteúdo para os buscadores.",
            "imagem_capa": "Envie a imagem em Acervo → Mídia. Ela aparece no site após aprovação.",
            "anexos": "Envie os arquivos em Acervo → Mídia e selecione os que devem acompanhar a matéria.",
            "comentarios_habilitados": "Permite que leitores enviem comentários nesta matéria.",
            "quiz_habilitado": "Exibe um quiz na matéria quando houver perguntas selecionadas.",
            "perguntas": "Crie e aprove as perguntas em Acervo → Perguntas do quiz. Depois, selecione as que quer incluir.",
        }
        widgets = {
            "data_editorial": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "corpo": EditorTexto("Corpo do texto", rows=16, complementos=True),
            "resumo": EditorTexto("Resumo", rows=4, complementos=True),
            "seo_descricao": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, usuario, publicacao=None, **kwargs):
        if publicacao is not None:
            versao = publicacao.versao_atual
            kwargs["initial"] = {
                **{
                    campo: getattr(versao, campo)
                    for campo in self.Meta.fields
                    if campo not in {"tags", "anexos", "perguntas"}
                },
                "tags": list(versao.tags.values_list("pk", flat=True)),
                "anexos": list(versao.anexos.values_list("pk", flat=True)),
                "perguntas": list(versao.perguntas.values_list("pk", flat=True)),
                "coautores": list(
                    versao.coautorias.exclude(autor_id=versao.autor_id).values_list("autor_id", flat=True)
                ),
                "slug": publicacao.slug,
                "versao": versao.pk,
            }
        super().__init__(*args, **kwargs)
        if publicacao is not None:
            self.fields["slug"].disabled = True
            self.fields["versao"].required = True
        data = self.fields["data_editorial"]
        if publicacao is not None and publicacao.publicada_em:
            data.disabled = True
            data.help_text = "A data original é preservada após a primeira publicação."
            self.data_original = (publicacao.versao_publica or publicacao.versao_atual).data_editorial
            self.initial["data_editorial"] = self.data_original or timezone.localdate(publicacao.publicada_em)
        elif not self.initial.get("data_editorial") or self.initial["data_editorial"] >= timezone.localdate():
            data.widget.attrs["min"] = timezone.localdate().isoformat()
        self.fields["categoria"].queryset = Categoria.objects.filter(situacao=Categoria.Situacao.APROVADA)
        self.fields["tags"].queryset = Tag.objects.filter(situacao=Tag.Situacao.APROVADA)
        if not usuario.is_superuser:
            autores = Q(usuario=usuario)
            if publicacao and hasattr(publicacao, "submissao"):
                autores |= Q(pk=publicacao.versao_atual.autor_id)
            self.fields["autor"].queryset = Autor.objects.filter(autores)
            if publicacao is None:
                self.initial["autor"] = self.fields["autor"].queryset.values_list("pk", flat=True).first()
        biblioteca = ArquivoMidia.objects.filter(
            Q(situacao=ArquivoMidia.Situacao.APROVADA)
            | Q(situacao=ArquivoMidia.Situacao.PENDENTE, autor=usuario)
            | Q(pk__in=self.initial.get("anexos", []))
            | Q(pk=getattr(self.initial.get("imagem_capa"), "pk", None)),
        )
        biblioteca = biblioteca.filter(confidencial=False)
        self.fields["imagem_capa"].queryset = biblioteca.filter(tipo=ArquivoMidia.Tipo.IMAGEM)
        self.fields["imagem_capa"].label = "Imagem de capa"
        self.fields["anexos"].queryset = biblioteca
        self.fields["perguntas"].queryset = PerguntaQuiz.objects.filter(
            Q(ativa=True, estado=PerguntaQuiz.Estado.APROVADA) | Q(pk__in=self.initial.get("perguntas", [])),
        )
        elegiveis = Q(usuario__is_active=True) | (Q(leitor__ativo=True) & ~Q(leitor__usuario__is_active=False))
        ids_anteriores = self.initial.get("coautores", [])
        self.fields["coautores"].queryset = Autor.objects.filter(elegiveis | Q(pk__in=ids_anteriores))
        if publicacao is not None and (proposta := getattr(publicacao, "submissao", None)) and proposta.vinculo_autoria_obrigatorio:
            for campo in ("autor", "coautores"):
                self.fields[campo].disabled = True
                self.fields[campo].help_text = "A assinatura vem das contas de leitor vinculadas à proposta."
        self.order_fields(["titulo", "slug", "subtitulo", "resumo", "corpo", "autor", "coautores", "categoria", "tags"])

    def clean(self):
        dados = super().clean()
        autor = dados.get("autor")
        coautores = dados.get("coautores")
        if coautores is not None:
            assinaturas = [*([autor] if autor else []), *coautores.select_related("leitor")]
            contas = [item.usuario_id or (item.leitor.usuario_id if item.leitor_id else None) for item in assinaturas]
            contas = [conta for conta in contas if conta]
            if (autor and autor in coautores) or len(contas) != len(set(contas)):
                self.add_error("coautores", "Inclua cada pessoa uma única vez na assinatura.")
            elif any(not (pessoa.usuario_id or pessoa.leitor_id) for pessoa in coautores):
                self.add_error("coautores", "Vincule uma conta a cada coautor para que possa aceitar o convite.")
        return dados

    def clean_slug(self):
        slug = self.cleaned_data["slug"]
        if not self.fields["slug"].disabled and Publicacao.objects.filter(slug=slug).exists():
            raise forms.ValidationError("Este endereço já está em uso.")
        return slug

    def clean_corpo(self):
        corpo = sanitizar_html(self.cleaned_data["corpo"])
        if not corpo.strip():
            raise forms.ValidationError("Escreva o conteúdo da publicação.")
        return corpo

    def clean_data_editorial(self):
        if self.fields["data_editorial"].disabled:
            return self.data_original
        data = self.cleaned_data["data_editorial"]
        if data and data != self.initial.get("data_editorial") and data < timezone.localdate():
            raise forms.ValidationError("Escolha a data de hoje ou uma data futura.")
        return data

    def clean_resumo(self):
        return sanitizar_html(self.cleaned_data["resumo"])


class AcaoEditorialForm(forms.Form):
    versao = forms.IntegerField(widget=forms.HiddenInput)


class AtribuicaoForm(AcaoEditorialForm):
    revisores = forms.ModelMultipleChoiceField(queryset=get_user_model().objects.none(), required=False)
    aleatorios = forms.IntegerField(
        label="Quantidade para atribuição aleatória", required=False, min_value=1, max_value=10,
    )

    def clean(self):
        dados = super().clean()
        if bool(dados.get("aleatorios")) == bool(dados.get("revisores")):
            raise forms.ValidationError("Selecione nomes ou informe a quantidade para o sorteio.")
        return dados

    def __init__(self, *args, autoria, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["revisores"].queryset = get_user_model().objects.filter(
            Q(groups__name=GRUPO_REVISOR) | Q(is_superuser=True), is_staff=True, is_active=True,
        ).exclude(pk__in=autoria).distinct().order_by("username")


class DecisaoForm(AcaoEditorialForm):
    decisao = forms.ChoiceField(
        label="Decisão",
        choices=[(valor, rotulo) for valor, rotulo in Revisao.Decisao.choices if valor != Revisao.Decisao.PENDENTE],
    )
    observacoes = forms.CharField(label="Observações", required=False, widget=forms.Textarea(attrs={"rows": 4}))


class AgendamentoForm(AcaoEditorialForm):
    quando = forms.DateTimeField(
        label="Data e hora",
        help_text="Informe quando a publicação deve entrar no ar, no fuso horário da instalação.",
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["quando"].widget.attrs["min"] = timezone.localtime().strftime("%Y-%m-%dT%H:%M")


class BuscaForm(forms.Form):
    NO_AR = "no_ar"

    q = forms.CharField(label="Buscar publicações", max_length=150, required=False,
                        widget=forms.TextInput(attrs={"type": "search"}))
    estado = forms.ChoiceField(
        label="Estado", required=False, choices=[("", "Todos"), (NO_AR, "No ar (com versão pública)"), *Publicacao.Estado.choices],
    )


class AutoriaForm(AcaoEditorialForm):
    decisao = forms.ChoiceField(
        label="Sua decisão",
        choices=[
            (Coautoria.Estado.CONFIRMADA, "Confirmo a atribuição"),
            (Coautoria.Estado.REJEITADA, "Recuso a atribuição"),
        ],
    )


class BuscaPublicaForm(forms.Form):
    q = forms.CharField(label="Termo", label_suffix="", max_length=250, required=False,
                        widget=forms.TextInput(attrs={"type": "search"}))
    autor = forms.CharField(label="Autor", label_suffix="", max_length=150, required=False)
    categoria = forms.SlugField(label="Categoria", label_suffix="", max_length=255, required=False)
    tag = forms.SlugField(label="Tag", label_suffix="", max_length=255, required=False)
    data_de = forms.DateField(
        label="Data de", required=False, input_formats=["%Y-%m-%d", "%d/%m/%Y"],
    )
    data_ate = forms.DateField(
        label="Data até", required=False, input_formats=["%Y-%m-%d", "%d/%m/%Y"],
    )
    ordem = forms.ChoiceField(label="Ordenar por", label_suffix="", required=False, choices=[
        ("recentes", "Mais recentes"), ("antigos", "Mais antigos"),
        ("titulo_az", "Título A-Z"), ("titulo_za", "Título Z-A"),
    ])

    def preparar_filtros(self, *, categorias, autores, tags):
        for nome, itens, rotulo in (
            ("categoria", categorias, "Todas as categorias"), ("autor", autores, "Todos os autores"),
            ("tag", tags, "Todas as tags"),
        ):
            opcoes = [("", rotulo), *((item.slug, str(item)) for item in itens)]
            atual = self.data.get(nome, "")
            if atual and atual not in dict(opcoes):
                opcoes.append((atual, atual))
            self.fields[nome].widget = forms.Select(choices=opcoes)
        for nome in ("data_de", "data_ate"):
            self.fields[nome].widget = forms.DateInput(format="%d/%m/%Y", attrs={
                "class": "busca-datepicker-input", "placeholder": "dd/mm/aaaa", "inputmode": "numeric",
                "autocomplete": "off", "data-datepicker-input": "",
            })


class ComentarioRevisaoForm(AcaoEditorialForm):
    trecho = forms.CharField(label="Trecho", required=False, max_length=2000)
    contexto = forms.CharField(label="Contexto ou âncora", required=False, max_length=2000)
    sugestao = forms.CharField(label="Sugestão", required=False, max_length=4000, widget=forms.Textarea(attrs={"rows": 3}))
    comentario = forms.CharField(label="Comentário", max_length=4000, widget=forms.Textarea(attrs={"rows": 4}))


class ResolverComentarioForm(AcaoEditorialForm):
    comentario = forms.ModelChoiceField(
        label="Comentário resolvido", queryset=ComentarioRevisao.objects.none(),
    )

    def __init__(self, *args, publicacao_id, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["comentario"].queryset = ComentarioRevisao.objects.filter(
            versao__publicacao_id=publicacao_id, resolvido_em__isnull=True,
        )
        self.fields["comentario"].label_from_instance = lambda item: item.comentario[:90]
