from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("editorial", "0042_sugestaoseo")]

    operations = [
        migrations.AlterField(
            model_name="arquivosubmissao", name="tipo",
            field=models.CharField(max_length=8, choices=[
                ("revisao", "Revisão da equipe editorial"),
                ("autor", "Versão atualizada pelo autor"),
                ("imagem", "Imagem da proposta"),
            ]),
        ),
    ]
