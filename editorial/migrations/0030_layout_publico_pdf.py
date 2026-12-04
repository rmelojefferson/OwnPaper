import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("editorial", "0029_identidades_e_desempenho")]

    operations = [
        migrations.AddField(
            model_name="configuracaosite", name="pdf_papel",
            field=models.CharField(choices=[("a4", "A4"), ("letter", "Carta")], default="a4", max_length=6, verbose_name="Papel"),
        ),
        migrations.AddField(
            model_name="configuracaosite", name="pdf_orientacao",
            field=models.CharField(choices=[("portrait", "Retrato"), ("landscape", "Paisagem")], default="portrait", max_length=9,
                                   verbose_name="Orientação"),
        ),
        migrations.AddField(
            model_name="configuracaosite", name="pdf_fonte",
            field=models.CharField(choices=[("Times-Roman", "Serifada"), ("Helvetica", "Sem serifa")], default="Times-Roman",
                                   max_length=11, verbose_name="Fonte"),
        ),
        migrations.AddField(
            model_name="configuracaosite", name="pdf_tamanho_fonte",
            field=models.PositiveSmallIntegerField(default=11, validators=[django.core.validators.MinValueValidator(9),
                django.core.validators.MaxValueValidator(16)], verbose_name="Tamanho do texto (pt)"),
        ),
        migrations.AddField(
            model_name="configuracaosite", name="pdf_margem_vertical",
            field=models.PositiveSmallIntegerField(default=20, validators=[django.core.validators.MinValueValidator(5),
                django.core.validators.MaxValueValidator(45)], verbose_name="Margens superior e inferior (mm)"),
        ),
        migrations.AddField(
            model_name="configuracaosite", name="pdf_margem_horizontal",
            field=models.PositiveSmallIntegerField(default=20, validators=[django.core.validators.MinValueValidator(5),
                django.core.validators.MaxValueValidator(45)], verbose_name="Margens laterais (mm)"),
        ),
    ]
