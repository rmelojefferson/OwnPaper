from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("editorial", "0046_avaliacao_das_propostas")]

    operations = [
        migrations.AddField(
            model_name="submissao", name="orcid_coautores_obrigatorio",
            field=models.BooleanField(default=False, db_default=False),
        ),
        migrations.AddField(
            model_name="submissao", name="revisao_pares_automatica",
            field=models.BooleanField(default=False, db_default=False),
        ),
        migrations.AddField(
            model_name="coautoriasubmissao", name="orcid", field=models.CharField(blank=True, db_default="", max_length=19),
        ),
        migrations.AddField(
            model_name="configuracaosite", name="submissoes_pares",
            field=models.CharField(
                max_length=10, default="manual", db_default="manual",
                choices=[("manual", "Atribuição manual"), ("sorteio", "Sorteio pelo painel"),
                         ("automatico", "Sorteio automático no recebimento")],
            ),
        ),
    ]
