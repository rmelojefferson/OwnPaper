from django.db import migrations, models
from django.db.models import Q
from django.utils import timezone


def preservar_fichas_no_ar(apps, schema_editor):
    autor = apps.get_model("editorial", "Autor")
    publicacao = apps.get_model("editorial", "Publicacao")
    coautoria = apps.get_model("editorial", "Coautoria")
    publicadas = publicacao.objects.filter(versao_publica__isnull=False).order_by()
    assinaturas = publicadas.values("versao_publica__autor_id")
    coautores = coautoria.objects.filter(
        versao_id__in=publicadas.values("versao_publica_id"), estado="confirmada",
    ).order_by().values("autor_id")
    autor.objects.filter(leitor__isnull=False).filter(Q(pk__in=assinaturas) | Q(pk__in=coautores)).update(
        ficha_liberada=True, ficha_publicada_em=timezone.now(),
    )


class Migration(migrations.Migration):
    dependencies = [("editorial", "0043_imagens_submissao")]

    operations = [
        migrations.AddField(model_name="autor", name="ficha_liberada", field=models.BooleanField(default=False, db_default=False)),
        migrations.AddField(model_name="autor", name="ficha_publicada_em", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(
            model_name="submissao", name="orcid_publicacao_obrigatorio", field=models.BooleanField(default=False, db_default=False),
        ),
        migrations.RunPython(preservar_fichas_no_ar, migrations.RunPython.noop),
    ]
