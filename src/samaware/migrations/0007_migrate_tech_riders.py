from django.db import migrations


def riders_to_requirements(apps, schema_editor):
    TechRider = apps.get_model("samaware", "TechRider")
    TechRequirement = apps.get_model("samaware", "TechRequirement")

    for rider in TechRider._base_manager.all().iterator():
        requirement = TechRequirement._base_manager.create(
            event_id=rider.event_id,
            submission_id=rider.submission_id,
            author_id=rider.author_id,
            title="Tech Rider",
            text=rider.text,
            status="new",
            team=None,
        )
        # save() sets the auto_now fields, so restore the original timestamps
        TechRequirement._base_manager.filter(pk=requirement.pk).update(
            created=rider.created, updated=rider.updated
        )


def requirements_to_riders(apps, schema_editor):
    TechRider = apps.get_model("samaware", "TechRider")
    TechRequirement = apps.get_model("samaware", "TechRequirement")

    submission_ids = (
        TechRequirement._base_manager.exclude(status="wont_do")
        .order_by("submission_id")
        .values_list("submission_id", flat=True)
        .distinct()
    )
    for submission_id in submission_ids:
        requirements = list(
            TechRequirement._base_manager.filter(submission_id=submission_id)
            .exclude(status="wont_do")
            .order_by("created", "pk")
        )
        first = requirements[0]
        rider = TechRider._base_manager.create(
            event_id=first.event_id,
            submission_id=submission_id,
            author_id=first.author_id,
            text="\n\n".join(f"## {req.title}\n\n{req.text}" for req in requirements),
        )
        TechRider._base_manager.filter(pk=rider.pk).update(created=first.created)


class Migration(migrations.Migration):
    dependencies = [
        ("samaware", "0006_tech_requirements"),
    ]

    operations = [
        migrations.RunPython(riders_to_requirements, reverse_code=requirements_to_riders),
    ]
