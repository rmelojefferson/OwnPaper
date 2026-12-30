import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("editorial", "0047_orcid_da_autoria_e_sorteio")]

    operations = [
        migrations.AddField(
            model_name="configuracaosite",
            name="submissoes_revisao_cega",
            field=models.BooleanField(db_default=False, default=False),
        ),
        migrations.AddField(
            model_name="submissao",
            name="revisao_cega",
            field=models.BooleanField(db_default=False, default=False),
        ),
        migrations.CreateModel(
            name="VersaoCegaSubmissao",
            fields=[
                ("id", models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("arquivo", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="editorial.arquivomidia")),
                ("original", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="+", to="editorial.arquivomidia")),
                ("submissao", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="versoes_cegas", to="editorial.submissao")),
            ],
        ),
    ]
