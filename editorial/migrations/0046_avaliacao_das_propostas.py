import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("editorial", "0045_coautores_de_submissoes"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="leitor", name="orcid_busca_coautoria", field=models.BooleanField(default=False, db_default=False),
        ),
        migrations.AddField(
            model_name="arquivosubmissao", name="usar_na_materia", field=models.BooleanField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="arquivosubmissao", name="envio",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                    related_name="arquivos_submissao", to="editorial.emailfila"),
        ),
        migrations.CreateModel(
            name="RodadaRevisaoSubmissao",
            fields=[
                ("id", models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("criada_em", models.DateTimeField(auto_now_add=True)),
                ("encerrada_em", models.DateTimeField(blank=True, null=True)),
                ("manuscrito", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                                  related_name="+", to="editorial.arquivomidia")),
                ("submissao", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,
                                                 related_name="rodadas_revisao", to="editorial.submissao")),
            ],
            options={"ordering": ["-pk"], "constraints": [models.UniqueConstraint(
                condition=models.Q(encerrada_em__isnull=True), fields=("submissao",), name="editorial_submissao_rodada_ativa",
            )]},
        ),
        migrations.CreateModel(
            name="ParecerSubmissao",
            fields=[
                ("id", models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("estado", models.CharField(blank=True, max_length=12, choices=[
                    ("aceita", "Aceita"), ("ajustes", "Ajustes solicitados"), ("rejeitada", "Rejeitada"),
                ])),
                ("observacao", models.TextField(blank=True)),
                ("decidida_em", models.DateTimeField(blank=True, null=True)),
                ("arquivo", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                               related_name="+", to="editorial.arquivomidia")),
                ("revisor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                               related_name="pareceres_submissoes", to=settings.AUTH_USER_MODEL)),
                ("rodada", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,
                                              related_name="pareceres", to="editorial.rodadarevisaosubmissao")),
            ],
            options={"ordering": ["pk"], "constraints": [models.UniqueConstraint(
                fields=("rodada", "revisor"), name="editorial_parecer_revisor_rodada",
            )]},
        ),
    ]
