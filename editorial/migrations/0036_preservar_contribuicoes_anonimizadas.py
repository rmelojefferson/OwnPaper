import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("editorial", "0035_emailfila_expira_em")]
    operations = [
        migrations.AlterField(
            model_name="avaliacao",
            name="autor",
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, to="editorial.leitor"),
        ),
        migrations.AlterField(
            model_name="submissao",
            name="leitor",
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, to="editorial.leitor"),
        ),
        migrations.AlterField(
            model_name="historicoquiz",
            name="leitor",
            field=models.ForeignKey(
                null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="historico_quiz", to="editorial.leitor",
            ),
        ),
    ]
