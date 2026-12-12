import django.db.models.deletion
from django.db import migrations, models


def move_messages_to_profiles(apps, schema_editor):
    CareMessage = apps.get_model("samaware", "SpeakerCareMessage")
    SpeakerProfile = apps.get_model("person", "SpeakerProfile")

    for message in CareMessage._base_manager.all().iterator():
        profile = SpeakerProfile._base_manager.get(
            user_id=message.speaker_user_id,
            event_id=message.event_id,
        )
        message.speaker_id = profile.pk
        message.save(update_fields=["speaker"])


def restore_user_references(apps, schema_editor):
    CareMessage = apps.get_model("samaware", "SpeakerCareMessage")

    for message in CareMessage._base_manager.all().iterator():
        message.speaker_user_id = message.speaker.user_id
        message.save(update_fields=["speaker_user"])


class Migration(migrations.Migration):
    dependencies = [
        ("person", "0043_alter_usereventpreferences_unique_together_and_more"),
        ("samaware", "0004_remove_samawaresettings_event_and_more"),
    ]

    operations = [
        # Keep the old User FK and its database constraint under a temporary name
        migrations.RenameField(
            model_name="speakercaremessage",
            old_name="speaker",
            new_name="speaker_user",
        ),
        # Add the new FK as nullable until it has been populated
        migrations.AddField(
            model_name="speakercaremessage",
            name="speaker",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="speaker_care_messages",
                to="person.speakerprofile",
            ),
        ),
        migrations.RunPython(
            move_messages_to_profiles,
            reverse_code=restore_user_references,
        ),
        migrations.RemoveField(
            model_name="speakercaremessage",
            name="speaker_user",
        ),
        migrations.AlterField(
            model_name="speakercaremessage",
            name="speaker",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="speaker_care_messages",
                to="person.speakerprofile",
            ),
        ),
    ]
