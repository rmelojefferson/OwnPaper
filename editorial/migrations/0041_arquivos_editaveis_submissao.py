import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("editorial", "0040_preferencias_orcid")]

    operations = [
        migrations.AlterField(model_name="arquivomidia", name="content_type", field=models.CharField(max_length=127)),
        migrations.CreateModel(
            name="ArquivoSubmissao",
            fields=[
                ("id", models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("tipo", models.CharField(choices=[("revisao", "Revisão da equipe editorial"), ("autor", "Versão atualizada pelo autor")], max_length=8)),
                ("criado_em", models.DateTimeField(auto_now_add=True)),
                ("arquivo", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, to="editorial.arquivomidia")),
                ("envio", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="arquivo_submissao", to="editorial.emailfila")),
                ("submissao", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="arquivos_adicionais", to="editorial.submissao")),
            ],
            options={"ordering": ["-pk"]},
        ),
    ]
