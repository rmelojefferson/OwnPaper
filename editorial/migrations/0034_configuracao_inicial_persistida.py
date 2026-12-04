from django.db import migrations


def configurar_instalacao(apps, schema_editor):
    ConfiguracaoSite = apps.get_model("editorial", "ConfiguracaoSite")
    configuracoes = ConfiguracaoSite.objects.using(schema_editor.connection.alias)
    configuracao, criada = configuracoes.get_or_create(pk=1)
    if criada:
        return
    configuracao.apoio_pix_ativo = bool(configuracao.apoio_pix or configuracao.apoio_pix_codigo)
    configuracao.apoio_bitcoin_ativo = bool(configuracao.apoio_bitcoin)
    configuracao.apoio_ethereum_ativo = bool(configuracao.apoio_ethereum)
    configuracao.apoio_link_ativo = bool(configuracao.apoio_link)
    configuracao.save(update_fields=("apoio_pix_ativo", "apoio_bitcoin_ativo", "apoio_ethereum_ativo", "apoio_link_ativo"))


class Migration(migrations.Migration):
    dependencies = [("editorial", "0033_configuracao_e_meios_de_apoio")]
    operations = [migrations.RunPython(configurar_instalacao, migrations.RunPython.noop)]
