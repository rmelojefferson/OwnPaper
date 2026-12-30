import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("editorial", "0044_orcid_e_ficha_autoria")]

    operations = [
        migrations.AddField(
            model_name="submissao", name="vinculo_autoria_obrigatorio", field=models.BooleanField(default=False, db_default=False),
        ),
        migrations.CreateModel(
            name="CoautoriaSubmissao",
            fields=[
                ("id", models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("estado", models.CharField(choices=[("pendente", "Pendente"), ("confirmada", "Confirmada"),
                                                     ("rejeitada", "Rejeitada")], default="pendente", max_length=12)),
                ("ordem", models.PositiveIntegerField()),
                ("decidida_em", models.DateTimeField(blank=True, null=True)),
                ("leitor", models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL,
                                             related_name="convites_autoria", to="editorial.leitor")),
                ("submissao", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,
                                                related_name="coautorias", to="editorial.submissao")),
            ],
            options={
                "ordering": ["ordem", "pk"],
                "constraints": [models.UniqueConstraint(fields=("submissao", "leitor"), name="editorial_coautor_por_proposta")],
            },
        ),
    ]
