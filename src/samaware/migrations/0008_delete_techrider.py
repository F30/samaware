from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("samaware", "0007_migrate_tech_riders"),
    ]

    operations = [
        migrations.DeleteModel(
            name="TechRider",
        ),
    ]
