from django.db import migrations, models
from django.db.models import Exists, OuterRef, Subquery


def migrar_orcid(apps, schema_editor):
    banco = schema_editor.connection.alias
    Autor = apps.get_model("editorial", "Autor")
    Leitor = apps.get_model("editorial", "Leitor")
    IdentidadeLeitor = apps.get_model("editorial", "IdentidadeLeitor")
    Autor.objects.using(banco).filter(leitor__isnull=True).exclude(orcid="").update(exibir_orcid=True)
    identidades = IdentidadeLeitor.objects.using(banco).filter(
        leitor_id=OuterRef("pk"), provedor="orcid", sujeito__regex=r"^[0-9]{4}-[0-9]{4}-[0-9]{4}-[0-9]{3}[0-9X]$",
    ).order_by("pk")
    Leitor.objects.using(banco).filter(Exists(identidades), orcid="").update(orcid=Subquery(identidades.values("sujeito")[:1]))


class Migration(migrations.Migration):
    dependencies = [("editorial", "0039_leitor_nome_usuario")]

    operations = [
        migrations.AddField(model_name="autor", name="exibir_orcid", field=models.BooleanField(default=False, db_default=False)),
        migrations.AddField(model_name="leitor", name="exibir_orcid", field=models.BooleanField(default=False, db_default=False)),
        migrations.AddField(model_name="configuracaosite", name="submissoes_orcid_obrigatorio", field=models.BooleanField(null=True, blank=True)),
        migrations.RunPython(migrar_orcid, migrations.RunPython.noop),
    ]
