from django.db import migrations, models
from django.db.models import F, Q


def preservar_aceites(apps, schema_editor):
    banco = schema_editor.connection.alias
    Coautoria = apps.get_model("editorial", "Coautoria")
    Convite = apps.get_model("editorial", "CoautoriaSubmissao")
    assinaturas = Coautoria.objects.using(banco)
    coautorias = assinaturas.filter(Q(versao__autor__isnull=True) | ~Q(autor_id=F("versao__autor_id")))
    propostas_confirmadas = set(Convite.objects.using(banco).filter(
        estado="confirmada", decidida_em__isnull=False, leitor__isnull=False, submissao__publicacao__isnull=False,
    ).values_list("submissao__publicacao_id", "leitor_id"))

    comprovadas = []
    for item in coautorias.filter(estado="confirmada", decidida_em__isnull=False).select_related(
        "versao", "autor", "autor__leitor",
    ).iterator():
        contas = {item.autor.usuario_id, item.autor.leitor.usuario_id if item.autor.leitor_id else None}
        aceite_pessoal = item.decidida_por_id and item.decidida_por_id in contas and item.decidida_por_id != item.atribuida_por_id
        aceite_na_proposta = (item.versao.publicacao_id, item.autor.leitor_id) in propostas_confirmadas
        if aceite_pessoal or aceite_na_proposta:
            comprovadas.append(item.pk)

    assinaturas.filter(pk__in=comprovadas).update(aceite_explicito=True)
    coautorias.filter(
        estado="confirmada", aceite_explicito=False, versao_id=F("versao__publicacao__versao_atual_id"),
    ).filter(Q(versao__publicacao__versao_publica__isnull=True) | ~Q(versao_id=F("versao__publicacao__versao_publica_id"))).update(
        estado="pendente", decidida_em=None, decidida_por=None,
    )


class Migration(migrations.Migration):
    dependencies = [("editorial", "0049_identidade_unica")]

    operations = [
        migrations.AddField(
            model_name="coautoria", name="aceite_explicito",
            field=models.BooleanField(db_default=False, default=False),
        ),
        migrations.RunPython(preservar_aceites, migrations.RunPython.noop),
    ]
