from django.db import migrations, models


def recuperar_datas_publicas(apps, schema_editor):
    publicacoes = apps.get_model("editorial", "Publicacao").objects.using(schema_editor.connection.alias)
    eventos = apps.get_model("editorial", "EventoEditorial").objects.using(schema_editor.connection.alias)
    for publicacao in publicacoes.filter(eventos__acao="publicou").distinct().iterator():
        historico = eventos.filter(publicacao=publicacao, acao="publicou").order_by("criado_em", "pk")
        primeira = historico.first()
        ultima = historico.exclude(versao_id=primeira.versao_id).last()
        data_original = min(publicacao.publicada_em or primeira.criado_em, primeira.criado_em)
        publicacoes.filter(pk=publicacao.pk).update(
            publicada_em=data_original, atualizada_publicamente_em=ultima.criado_em if ultima else None,
        )


class Migration(migrations.Migration):
    dependencies = [("editorial", "0036_preservar_contribuicoes_anonimizadas")]
    operations = [
        migrations.AddField(
            model_name="publicacao",
            name="atualizada_publicamente_em",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(recuperar_datas_publicas, migrations.RunPython.noop),
    ]
