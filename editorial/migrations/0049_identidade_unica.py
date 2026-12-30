import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def vincular_perfis(apps, schema_editor):
    banco = schema_editor.connection.alias
    Usuario = apps.get_model(settings.AUTH_USER_MODEL)
    Leitor = apps.get_model("editorial", "Leitor")
    Autor = apps.get_model("editorial", "Autor")
    usuarios = Usuario.objects.using(banco)
    leitores = Leitor.objects.using(banco)
    por_email = {usuario.email.casefold(): usuario for usuario in usuarios.exclude(email="")}
    reservados = {nome.casefold() for nome in usuarios.values_list("username", flat=True)}
    perfis = list(leitores.order_by("pk"))
    leitores.exclude(nome_usuario="").update(nome_usuario="")
    for leitor in perfis:
        email = leitor.email.casefold()
        usuario = por_email.get(email)
        if not usuario:
            nome = leitor.nome_usuario
            if not nome or nome.casefold() in reservados:
                base = f"leitor{leitor.pk}"
                nome = base
                sufixo = 1
                while nome.casefold() in reservados:
                    sufixo += 1
                    nome = f"{base}conta{sufixo}"
            usuario = usuarios.create(
                username=nome, email=email, first_name=leitor.nome, password="!", is_active=leitor.ativo,
            )
            reservados.add(nome.casefold())
            por_email[email] = usuario
        elif leitor.nome_usuario and usuario.password.startswith("!") and leitor.nome_usuario.casefold() not in reservados:
            usuario.username = leitor.nome_usuario
            usuario.save(using=banco, update_fields=["username"])
            reservados.add(usuario.username.casefold())
        apelido = usuario.username if leitor.nome_usuario or usuario.is_staff else ""
        mudancas = {"usuario_id": usuario.pk, "nome_usuario": apelido}
        if leitor.nome_usuario and leitor.nome_usuario != apelido and not leitor.username_legado:
            mudancas["username_legado"] = leitor.nome_usuario
        leitores.filter(pk=leitor.pk).update(**mudancas)
        if usuario.is_staff:
            autores = Autor.objects.using(banco)
            autor = autores.filter(leitor_id=leitor.pk).first()
            if autor and not autores.filter(usuario_id=usuario.pk).exists():
                autores.filter(pk=autor.pk, usuario_id__isnull=True).update(usuario_id=usuario.pk)
            elif not autor:
                autores.filter(usuario_id=usuario.pk, leitor_id__isnull=True).update(leitor_id=leitor.pk)


class Migration(migrations.Migration):
    dependencies = [migrations.swappable_dependency(settings.AUTH_USER_MODEL), ("editorial", "0048_revisao_cega")]

    operations = [
        migrations.AddField(
            model_name="leitor",
            name="usuario",
            field=models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                       related_name="perfil_leitor", to=settings.AUTH_USER_MODEL),
        ),
        migrations.AlterField(
            model_name="leitor", name="nome_usuario",
            field=models.CharField(blank=True, db_default="", db_index=True, max_length=150),
        ),
        migrations.RunSQL(
            "CREATE UNIQUE INDEX ownpaper_conta_username_ci ON auth_user (LOWER(username));",
            "DROP INDEX ownpaper_conta_username_ci;",
        ),
        migrations.RunSQL(
            "CREATE UNIQUE INDEX ownpaper_conta_email_ci ON auth_user (LOWER(email)) WHERE email <> '';",
            "DROP INDEX ownpaper_conta_email_ci;",
        ),
        migrations.RunPython(vincular_perfis),
    ]
