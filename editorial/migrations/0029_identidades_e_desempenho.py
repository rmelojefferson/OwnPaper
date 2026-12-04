import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("editorial", "0028_identidade_cabecalho_publico")]

    operations = [
        migrations.CreateModel(
            name="IdentidadeLeitor",
            fields=[
                ("id", models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("provedor", models.CharField(max_length=16)),
                ("sujeito", models.CharField(max_length=255)),
                ("leitor", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,
                                             related_name="identidades_externas", to="editorial.leitor")),
            ],
            options={"constraints": [models.UniqueConstraint(fields=("provedor", "sujeito"),
                                                              name="editorial_identidade_leitor_unica")]},
        ),
        migrations.AddField(
            model_name="respostaquiz",
            name="pergunta",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                    to="editorial.perguntaquiz"),
        ),
        migrations.AlterField(
            model_name="visitapublica", name="caminho", field=models.CharField(max_length=500),
        ),
    ]
