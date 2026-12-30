from datetime import timedelta

from django.db import migrations, models
from django.utils import timezone


def expirar_codigos_anteriores(apps, schema_editor):
    EmailFila = apps.get_model("editorial", "EmailFila")
    codigos = EmailFila.objects.using(schema_editor.connection.alias).filter(
        campanha__isnull=True, assunto__startswith="Código de acesso a ",
        texto__startswith="Seu código de acesso é ",
    )
    codigos.filter(estado="enviando").update(estado="cancelado", erro="Envio interrompido na atualização.")
    codigos.filter(estado="pendente", criado_em__lt=timezone.now() - timedelta(minutes=15)).update(
        estado="cancelado", erro="Código expirado.",
    )
    codigos.exclude(estado="pendente").update(texto="", html="")
    codigos.filter(estado="pendente").update(expira_em=models.F("criado_em") + timedelta(minutes=15))


class Migration(migrations.Migration):
    dependencies = [("editorial", "0034_configuracao_inicial_persistida")]
    operations = [
        migrations.AddField("emailfila", "expira_em", models.DateTimeField(db_index=True, null=True)),
        migrations.RunPython(expirar_codigos_anteriores, migrations.RunPython.noop),
    ]
