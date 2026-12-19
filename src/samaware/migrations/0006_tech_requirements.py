import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def delete_settings(apps, schema_editor):
    # Contentless leftovers, the table has no FK constraints yet
    apps.get_model("samaware", "SamAwareSettings")._base_manager.all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ("event", "0044_event_locales_json"),
        ("samaware", "0005_alter_speakercaremessage_speaker"),
        ("submission", "0108_alter_resource_description"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RunPython(delete_settings, reverse_code=migrations.RunPython.noop),
        migrations.AddField(
            model_name="samawaresettings",
            name="event",
            field=models.OneToOneField(default=1, on_delete=django.db.models.deletion.CASCADE, related_name="samaware_settings", to="event.event"),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="samawaresettings",
            name="requirement_teams",
            field=models.ManyToManyField(related_name="+", to="event.team"),
        ),
        migrations.CreateModel(
            name="TechRequirement",
            fields=[
                ("id", models.AutoField(auto_created=True, primary_key=True, serialize=False)),
                ("status", models.CharField(default="new", max_length=32)),
                ("title", models.CharField(max_length=200)),
                ("text", models.TextField()),
                ("sensitive", models.BooleanField(default=False)),
                ("created", models.DateTimeField(auto_now_add=True)),
                ("updated", models.DateTimeField(auto_now=True)),
                ("author", models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="authored_tech_requirements", to=settings.AUTH_USER_MODEL)),
                ("event", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="tech_requirements", to="event.event")),
                ("submission", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="tech_requirements", to="submission.submission")),
                ("team", models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="samaware_tech_requirements", to="event.team")),
            ],
            options={
                "ordering": ("created", "pk"),
            },
        ),
        migrations.CreateModel(
            name="TechRequirementComment",
            fields=[
                ("id", models.AutoField(auto_created=True, primary_key=True, serialize=False)),
                ("text", models.TextField()),
                ("created", models.DateTimeField(auto_now_add=True)),
                ("author", models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="authored_tech_requirement_comments", to=settings.AUTH_USER_MODEL)),
                ("requirement", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="comments", to="samaware.techrequirement")),
            ],
            options={
                "ordering": ("created", "pk"),
            },
        ),
    ]
