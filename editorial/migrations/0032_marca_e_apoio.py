import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("editorial", "0031_organiza_pagina_inicial")]

    operations = [
        migrations.AddField(
            model_name="configuracaosite", name="logo_publico_adaptavel",
            field=models.ForeignKey(blank=True, limit_choices_to={"confidencial": False, "content_type": "image/png",
                "situacao": "aprovada", "tipo": "imagem"}, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name="+", to="editorial.arquivomidia", verbose_name="Logo com cor automática"),
        ),
        migrations.AddField(
            model_name="configuracaosite", name="acao_publica_no_logo",
            field=models.BooleanField(default=False, verbose_name="Usar esta URL no logo"),
        ),
        migrations.AddField(
            model_name="configuracaosite", name="apoio_pix_codigo",
            field=models.CharField(blank=True, max_length=512, verbose_name="Pix Copia e Cola"),
        ),
        migrations.AddField(
            model_name="configuracaosite", name="apoio_paypal",
            field=models.URLField(blank=True, verbose_name="Link do PayPal"),
        ),
        migrations.AddField(
            model_name="configuracaosite", name="apoio_buymeacoffee",
            field=models.URLField(blank=True, verbose_name="Link do Buy Me a Coffee"),
        ),
        migrations.AlterField(
            model_name="configuracaosite", name="apoio_paypal",
            field=models.URLField(blank=True, default="https://www.paypal.com/br/home", verbose_name="Link do PayPal"),
        ),
        migrations.AlterField(
            model_name="configuracaosite", name="apoio_buymeacoffee",
            field=models.URLField(blank=True, default="https://buymeacoffee.com/", verbose_name="Link do Buy Me a Coffee"),
        ),
        migrations.AlterField(
            model_name="configuracaosite", name="apoio_pagseguro",
            field=models.URLField(blank=True, default="https://pagbank.com.br/"),
        ),
        migrations.AlterField(
            model_name="configuracaosite", name="apoio_ativo",
            field=models.BooleanField(default=True),
        ),
        migrations.AlterField(
            model_name="configuracaosite", name="descricao_seo",
            field=models.CharField(blank=True, default="OwnPaper é uma plataforma de publicação de código aberto para blogs, revistas e sites editoriais.",
                                   max_length=300),
        ),
        migrations.AlterField(
            model_name="configuracaosite", name="facebook_publico",
            field=models.URLField(blank=True, default="https://www.facebook.com/", verbose_name="URL do Facebook",
                                  validators=[django.core.validators.URLValidator(schemes=["https"])]),
        ),
        migrations.AlterField(
            model_name="configuracaosite", name="instagram_publico",
            field=models.URLField(blank=True, default="https://www.instagram.com/", verbose_name="URL do Instagram",
                                  validators=[django.core.validators.URLValidator(schemes=["https"])]),
        ),
    ]
