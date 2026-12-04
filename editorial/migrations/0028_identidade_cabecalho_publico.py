import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("editorial", "0027_aparencia_e_selecoes_da_home")]

    operations = [
        migrations.AddField(
            model_name="configuracaosite",
            name="logo_publico_claro",
            field=models.ForeignKey(
                blank=True, limit_choices_to={"confidencial": False, "situacao": "aprovada", "tipo": "imagem"},
                null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+",
                to="editorial.arquivomidia", verbose_name="Logo público no tema claro",
            ),
        ),
        migrations.AddField(
            model_name="configuracaosite",
            name="logo_publico_escuro",
            field=models.ForeignKey(
                blank=True, limit_choices_to={"confidencial": False, "situacao": "aprovada", "tipo": "imagem"},
                null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+",
                to="editorial.arquivomidia", verbose_name="Logo público no tema escuro",
            ),
        ),
        migrations.AddField(
            model_name="configuracaosite",
            name="instagram_publico",
            field=models.URLField(blank=True, validators=[django.core.validators.URLValidator(schemes=["https"])],
                                  verbose_name="URL do Instagram"),
        ),
        migrations.AddField(
            model_name="configuracaosite",
            name="facebook_publico",
            field=models.URLField(blank=True, validators=[django.core.validators.URLValidator(schemes=["https"])],
                                  verbose_name="URL do Facebook"),
        ),
        migrations.AddField(
            model_name="configuracaosite",
            name="acao_publica_rotulo",
            field=models.CharField(blank=True, max_length=48, verbose_name="Texto do botão no cabeçalho"),
        ),
        migrations.AddField(
            model_name="configuracaosite",
            name="acao_publica_url",
            field=models.URLField(blank=True, validators=[django.core.validators.URLValidator(schemes=["https"])],
                                  verbose_name="URL do botão no cabeçalho"),
        ),
    ]
