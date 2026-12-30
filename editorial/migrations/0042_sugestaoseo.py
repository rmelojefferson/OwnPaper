import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("editorial", "0041_arquivos_editaveis_submissao"), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]

    operations = [
        migrations.CreateModel(
            name="SugestaoSEO",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("estado", models.CharField(choices=[("pendente", "Na fila"), ("executando", "Gerando sugestões"),
                                                    ("concluida", "Concluída"), ("falhou", "Indisponível")],
                                            db_index=True, default="pendente", max_length=12)),
                ("entrada", models.JSONField(blank=True, default=dict)),
                ("resultado", models.JSONField(blank=True, default=dict)),
                ("criada_em", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("iniciada_em", models.DateTimeField(blank=True, null=True)),
                ("usuario", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL)),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=("estado",), condition=models.Q(estado="executando"), name="editorial_seo_uma_execucao"),
                models.UniqueConstraint(fields=("usuario",), condition=models.Q(estado__in=["pendente", "executando"]),
                                        name="editorial_seo_uma_por_usuario"),
            ]},
        ),
    ]
