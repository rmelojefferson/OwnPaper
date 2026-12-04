from django.db import migrations, models


def organizar_posicoes(apps, schema_editor):
    ConfiguracaoSite = apps.get_model("editorial", "ConfiguracaoSite")
    DestaqueHome = apps.get_model("editorial", "DestaqueHome")
    banco = schema_editor.connection.alias
    for configuracao in ConfiguracaoSite.objects.using(banco).all():
        for tipo in ("carrossel", "destaque"):
            itens = list(DestaqueHome.objects.using(banco).filter(
                configuracao=configuracao, tipo=tipo,
            ).order_by("ordem", "pk"))
            for posicao, item in enumerate(itens):
                item.ordem = posicao
            DestaqueHome.objects.using(banco).bulk_update(itens, ["ordem"])
            if tipo == "destaque" and len(itens) > configuracao.home_destaques_quantidade:
                configuracao.home_destaques_quantidade = len(itens)
                configuracao.save(using=banco, update_fields=["home_destaques_quantidade"])


class Migration(migrations.Migration):
    dependencies = [("editorial", "0030_layout_publico_pdf")]

    operations = [
        migrations.AddField(
            model_name="configuracaosite", name="home_destaques_quantidade",
            field=models.PositiveSmallIntegerField(default=2, verbose_name="Itens nos destaques"),
        ),
        migrations.RunPython(organizar_posicoes, migrations.RunPython.noop),
    ]
