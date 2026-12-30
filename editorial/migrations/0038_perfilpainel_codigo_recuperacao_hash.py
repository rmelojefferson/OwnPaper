from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("editorial", "0037_publicacao_atualizada_publicamente_em")]
    operations = [
        migrations.AddField(
            model_name="perfilpainel",
            name="codigo_recuperacao_hash",
            field=models.CharField(blank=True, db_default="", max_length=128),
        ),
    ]
