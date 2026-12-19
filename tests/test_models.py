from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from django.test import SimpleTestCase
from django.utils import timezone
from django.utils.formats import date_format
from django_scopes import scope
from pretalx.schedule.models import TalkSlot
from pretalx.submission.models import Submission

from samaware.models import SamAwareSettings, TechRequirement

from .lib import SamawareTestCase


class SamAwareSettingsTest(SamawareTestCase):
    def test_for_event_returns_existing_settings(self):
        with scope(event=self.event):
            existing = SamAwareSettings.objects.get(event=self.event)
            self.assertEqual(SamAwareSettings.for_event(self.event), existing)

    def test_for_event_creates_missing_settings(self):
        with scope(event=self.event):
            SamAwareSettings.objects.filter(event=self.event).delete()

            settings = SamAwareSettings.for_event(self.event)

            self.assertEqual(SamAwareSettings.objects.get(event=self.event), settings)


class TechRequirementQueriesTest(SamawareTestCase):
    def setUp(self):
        super().setUp()

        with scope(event=self.event):
            self.stage = self.event.teams.get(name='Stage Management')
            # Submissions 1 to 5 have a scheduled WIP slot in the fixture, 6 and 7 have none
            self.submissions = list(Submission.objects.filter(event=self.event).order_by('pk')[:7])

    def set_wip_start(self, submission, start):
        """
        Moves the submission's WIP slot to the given start (or unschedules it).
        """

        with scope(event=self.event):
            slot = TalkSlot.objects.get(submission=submission, schedule=self.event.wip_schedule)
            slot.start = start
            slot.end = start + timedelta(minutes=30) if start else None
            slot.save()

    def add_requirement(self, submission, **kwargs):
        with scope(event=self.event):
            return TechRequirement.objects.create(
                event=self.event,
                submission=submission,
                team=self.stage,
                title='Couches',
                **kwargs,
            )

    def test_with_slots_ordered_by_start(self):
        now = timezone.now()
        first, second, third = self.submissions[:3]
        # The first talk gets the latest start, so the order can't come from the pk
        self.set_wip_start(first, now + timedelta(hours=3))
        self.set_wip_start(second, now + timedelta(hours=1))
        self.set_wip_start(third, now + timedelta(hours=2))
        requirements = [self.add_requirement(s) for s in (first, second, third)]

        with scope(event=self.event):
            ordered = list(
                TechRequirement.with_slots.filter(event=self.event, pk__in=[r.pk for r in requirements])
            )

        self.assertEqual(
            [r.pk for r in ordered], [requirements[1].pk, requirements[2].pk, requirements[0].pk]
        )

    def test_with_slots_picks_first_scheduled_slot(self):
        now = timezone.now()
        submission = self.submissions[0]
        earliest = now + timedelta(hours=2)
        self.set_wip_start(submission, now + timedelta(hours=5))
        with scope(event=self.event):
            # A later scheduled slot and an unscheduled one, which must both be ignored for the first slot
            TalkSlot.objects.create(
                submission=submission,
                schedule=self.event.wip_schedule,
                start=earliest,
                end=earliest + timedelta(minutes=30),
                is_visible=True,
            )
            TalkSlot.objects.create(
                submission=submission, schedule=self.event.wip_schedule, start=None, is_visible=True
            )
        requirement = self.add_requirement(submission)

        with scope(event=self.event):
            requirements = TechRequirement.with_slots.filter(event=self.event).get(pk=requirement.pk)

        self.assertEqual(requirements.slot_start, earliest)

    def test_with_slots_for_unscheduled_submission(self):
        requirement = self.add_requirement(self.submissions[6])

        with scope(event=self.event):
            requirements = TechRequirement.with_slots.filter(event=self.event).get(pk=requirement.pk)

        self.assertIsNone(requirements.slot_start)
        self.assertIsNone(requirements.slot_room_id)

    def test_active(self):
        now = timezone.now()
        soon, later, past, wont_do = self.submissions[:4]
        self.set_wip_start(soon, now + timedelta(hours=1))
        self.set_wip_start(later, now + timedelta(hours=5))
        self.set_wip_start(past, now - timedelta(hours=1))
        self.set_wip_start(wont_do, now + timedelta(hours=1))
        soon_requirement = self.add_requirement(soon)
        later_requirement = self.add_requirement(later)
        unscheduled_requirement = self.add_requirement(self.submissions[6])
        self.add_requirement(past)
        self.add_requirement(wont_do, status=TechRequirement.Status.WONT_DO)

        with scope(event=self.event):
            requirements = TechRequirement.with_slots.filter(event=self.event)
            active = set(requirements.active())
            active_soon = set(requirements.active(timedelta(hours=2)))

        self.assertEqual(active, {soon_requirement, later_requirement, unscheduled_requirement})
        self.assertEqual(active_soon, {soon_requirement})


class TechRequirementTest(SimpleTestCase):
    def test_apply_edit_status_for_team_change(self):
        status = TechRequirement.Status
        for changed_fields in (['team'], ['team', 'title']):
            for initial in status:
                with self.subTest(changed_fields=changed_fields, initial=initial):
                    requirement = TechRequirement(status=initial)

                    previous = requirement.apply_edit_status(changed_fields)

                    self.assertEqual(requirement.status, status.NEW)
                    self.assertEqual(previous, initial if initial != status.NEW else None)

    def test_apply_edit_status_for_content_change(self):
        status = TechRequirement.Status
        for field in ('title', 'text'):
            for initial in status:
                with self.subTest(field=field, initial=initial):
                    requirement = TechRequirement(status=initial)
                    expected = (
                        status.UPDATED if initial in (status.PROCESSED, status.NEEDS_INFO) else initial
                    )

                    previous = requirement.apply_edit_status([field])

                    self.assertEqual(requirement.status, expected)
                    self.assertEqual(previous, initial if expected != initial else None)

    def test_apply_edit_status_without_team_or_content_change(self):
        requirement = TechRequirement(status=TechRequirement.Status.PROCESSED)
        for changed_fields in ([], ['sensitive']):
            with self.subTest(changed_fields=changed_fields):
                self.assertIsNone(requirement.apply_edit_status(changed_fields))
                self.assertEqual(requirement.status, TechRequirement.Status.PROCESSED)

    def test_get_late_change_warning(self):
        now = datetime(2026, 6, 1, 12, tzinfo=UTC)
        requirement = TechRequirement()
        for start, warns in (
            (None, False),
            (now - timedelta(seconds=1), False),
            (now, True),
            (now + timedelta(hours=24) - timedelta(seconds=1), True),
            (now + timedelta(hours=24), False),
        ):
            with (
                self.subTest(start=start),
                patch('samaware.models.timezone.now', return_value=now),
                patch.object(requirement, 'get_slot_start', return_value=start),
            ):
                warning = requirement.get_late_change_warning()

                if warns:
                    self.assertIn(date_format(timezone.localtime(start), 'SHORT_DATETIME_FORMAT'), warning)
                else:
                    self.assertIsNone(warning)


class TechRequirementSlotTest(SamawareTestCase):
    def test_get_slot_start_returns_earliest_scheduled_wip_slot(self):
        with scope(event=self.event):
            submission = Submission.objects.get(pk=1, event=self.event)
            wip_schedule = self.event.wip_schedule
            released_slot = submission.slots.get(schedule__version='v1.0')
            earliest = released_slot.start + timedelta(hours=1)
            submission.slots.filter(schedule=wip_schedule).update(
                start=earliest + timedelta(hours=1), end=earliest + timedelta(hours=2)
            )
            submission.slots.create(schedule=wip_schedule, start=None, is_visible=True)
            submission.slots.create(
                schedule=wip_schedule, start=earliest, end=earliest + timedelta(minutes=30), is_visible=True
            )

            self.assertEqual(TechRequirement(submission=submission).get_slot_start(), earliest)

    def test_get_slot_start_returns_none_without_a_scheduled_wip_slot(self):
        with scope(event=self.event):
            submission = Submission.objects.get(pk=1, event=self.event)
            submission.slots.filter(schedule=self.event.wip_schedule).update(start=None, end=None)

            self.assertIsNone(TechRequirement(submission=submission).get_slot_start())
