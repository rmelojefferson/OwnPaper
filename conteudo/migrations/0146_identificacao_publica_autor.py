from django.db import migrations, models
from django.db.models.functions import Lower


class Migration(migrations.Migration):
    dependencies = [("conteudo", "0145_codigos_personalizados")]

    operations = [
        migrations.AddField(
            model_name="autor",
            name="identificacao_publica",
            field=models.CharField(
                "Exibir na assinatura pública",
                choices=[("nome", "Nome"), ("username", "Nome de usuário"), ("ambos", "Nome e nome de usuário")],
                default="nome",
                help_text="Aplica-se às matérias e ao perfil. O nome de exibição tem prioridade quando preenchido.",
                max_length=8,
            ),
        ),
        migrations.AddConstraint(
            model_name="autor",
            constraint=models.UniqueConstraint(Lower("username"), name="conteudo_autor_username_ci"),
        ),
        migrations.RunSQL(
            "CREATE UNIQUE INDEX ownpaper_auth_user_username_ci ON auth_user (LOWER(username))",
            "DROP INDEX ownpaper_auth_user_username_ci",
        ),
    ]
