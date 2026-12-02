from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("editorial", "0001_initial")]
    operations = [
        migrations.RunSQL(
            "CREATE UNIQUE INDEX ownpaper_native_username_ci ON auth_user (LOWER(username))",
            "DROP INDEX ownpaper_native_username_ci",
        ),
    ]
