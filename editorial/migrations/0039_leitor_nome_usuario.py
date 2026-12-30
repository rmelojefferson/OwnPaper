from django.db import migrations, models
from django.db.models.functions import Lower


class Migration(migrations.Migration):
    dependencies = [("editorial", "0038_perfilpainel_codigo_recuperacao_hash")]

    operations = [
        migrations.AddField(
            model_name="leitor",
            name="nome_usuario",
            field=models.SlugField(blank=True, db_default="", max_length=80),
        ),
        migrations.AddConstraint(
            model_name="leitor",
            constraint=models.UniqueConstraint(
                Lower("nome_usuario"), condition=~models.Q(nome_usuario=""), name="editorial_leitor_nome_usuario_ci",
            ),
        ),
    ]
