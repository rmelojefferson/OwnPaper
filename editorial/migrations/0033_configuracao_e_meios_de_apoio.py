import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("editorial", "0032_marca_e_apoio")]

    operations = [
        migrations.AddField(
            model_name="configuracaosite", name="apoio_pix_qr",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                    related_name="+", to="editorial.arquivomidia"),
        ),
        migrations.AddField(
            model_name="configuracaosite", name="apoio_apoiase",
            field=models.URLField(blank=True, verbose_name="Link da APOIA.se"),
        ),
        migrations.AddField(
            model_name="configuracaosite", name="apoio_kofi",
            field=models.URLField(blank=True, verbose_name="Link do Ko-fi"),
        ),
        migrations.AlterField(
            model_name="configuracaosite", name="apoio_apoiase",
            field=models.URLField(blank=True, default="https://apoia.se/", verbose_name="Link da APOIA.se"),
        ),
        migrations.AlterField(
            model_name="configuracaosite", name="apoio_kofi",
            field=models.URLField(blank=True, default="https://ko-fi.com/", verbose_name="Link do Ko-fi"),
        ),
        *(
            migrations.AddField(
                model_name="configuracaosite", name=f"apoio_{campo}_ativo",
                field=models.BooleanField(default=ativo, verbose_name=rotulo),
            )
            for campo, ativo, rotulo in (
                ("pix", False, "Mostrar Pix no site"),
                ("pagseguro", True, "Mostrar PagBank no site"),
                ("paypal", True, "Mostrar PayPal no site"),
                ("buymeacoffee", True, "Mostrar Buy Me a Coffee no site"),
                ("apoiase", True, "Mostrar APOIA.se no site"),
                ("kofi", True, "Mostrar Ko-fi no site"),
                ("bitcoin", False, "Mostrar Bitcoin no site"),
                ("ethereum", False, "Mostrar Ethereum no site"),
                ("link", False, "Mostrar link adicional no site"),
            )
        ),
    ]
