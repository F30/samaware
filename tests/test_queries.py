from datetime import timedelta

from django.core.cache import cache
from django_scopes import scope, scopes_disabled
from pretalx.event.models import Event
from pretalx.person.models import SpeakerProfile
from pretalx.schedule.models import Schedule, TalkSlot
from pretalx.submission.models import Submission, SubmissionStates

from samaware import queries
from samaware.models import TechRequirement

from .lib import SamawareTestCase


class QueriesTest(SamawareTestCase):
    def test_relevant_submissions(self):
        with scope(event=self.event):
            relevant = set(queries.get_relevant_submissions(self.event).values_list('id', flat=True))

        # Confirmed talks, the canceled talk with visible released slots, but not the rejected one
        self.assertEqual(relevant, {1, 2, 3, 4, 5, 6})

        with scopes_disabled():
            rejected = Submission.objects.get(id=7)
            rejected.pending_state = SubmissionStates.ACCEPTED
            rejected.save()

        with scope(event=self.event):
            relevant = set(queries.get_relevant_submissions(self.event).values_list('id', flat=True))

        self.assertIn(7, relevant)

        with scopes_disabled():
            rejected.pending_state = None
            rejected.save()
            requirement = TechRequirement.objects.create(
                event=self.event,
                submission=rejected,
                team=self.event.teams.get(name='Stage Management'),
                title='Couches',
                status=TechRequirement.Status.WONT_DO,
                sensitive=True,
            )

        with scope(event=self.event):
            non_sensitive = set(queries.get_relevant_submissions(self.event).values_list('id', flat=True))
            with_sensitive = set(
                queries.get_relevant_submissions(self.event, include_sensitive=True).values_list(
                    'id', flat=True
                )
            )

        self.assertNotIn(7, non_sensitive)
        self.assertIn(7, with_sensitive)

        with scopes_disabled():
            requirement.sensitive = False
            requirement.save()

        with scope(event=self.event):
            non_sensitive = set(queries.get_relevant_submissions(self.event).values_list('id', flat=True))

        self.assertIn(7, non_sensitive)

    def test_relevant_submissions_hidden_released_slot(self):
        with scopes_disabled():
            TalkSlot.objects.filter(submission_id=6, schedule__version__isnull=False).update(
                is_visible=False
            )

        with scope(event=self.event):
            relevant = set(queries.get_relevant_submissions(self.event).values_list('id', flat=True))

        self.assertNotIn(6, relevant)

    def test_relevant_submissions_dropped_since_release(self):
        with scopes_disabled():
            submission = Submission.objects.get(id=1)
            submission.state = SubmissionStates.WITHDRAWN
            submission.save()
            TalkSlot.objects.filter(submission=submission, schedule=self.event.wip_schedule).delete()

        with scope(event=self.event):
            relevant = set(queries.get_relevant_submissions(self.event).values_list('id', flat=True))

        self.assertIn(1, relevant)

    def test_event_teams_with_all_events_and_saved_limits(self):
        with scopes_disabled():
            other_event = Event.objects.get(pk=self.event.pk)
            other_event.pk = None
            other_event.slug = 'samawarecon-2'
            other_event.save()

            team = self.event.organiser.teams.get(name='Stage Management')
            team.limit_events.add(self.event, other_event)

            teams = list(queries.get_event_teams(self.event))

        self.assertEqual([team.name for team in teams], ["Speakers' Desk", 'Stage Management', 'VOC'])

    def test_access_teams(self):
        with scopes_disabled():
            other_event = Event.objects.get(pk=self.event.pk)
            other_event.pk = None
            other_event.slug = 'samawarecon-2'
            other_event.save()

            sd = self.event.teams.get(name="Speakers' Desk")
            voc = self.event.teams.get(name='VOC')
            settings = self.event.samaware_settings
            settings.access_teams.set([sd, voc])
            voc.all_events = False
            voc.save()
            voc.limit_events.set([other_event])

            self.assertEqual(list(queries.get_access_teams(self.event)), [sd])
            settings.access_teams.clear()
            self.assertFalse(queries.get_access_teams(self.event).exists())

    def test_sensitive_requirement_teams(self):
        with scopes_disabled():
            sd = self.event.teams.get(name="Speakers' Desk")
            stm = self.event.teams.get(name='Stage Management')
            settings = self.event.samaware_settings

            settings.access_teams.set([stm])
            settings.sensitive_requirement_teams.set([sd, stm])
            self.assertEqual(list(queries.get_sensitive_requirement_teams(self.event)), [stm])

    def test_submissions_with_tech_requirements(self):
        with scope(event=self.event):
            first, second = Submission.objects.filter(event=self.event).order_by('pk')[:2]
            stm = self.event.teams.get(name='Stage Management')
            TechRequirement.objects.create(event=self.event, submission=first, team=stm, title='Public')
            TechRequirement.objects.create(
                event=self.event, submission=second, team=stm, title='Secret', sensitive=True
            )

            non_sensitive = set(queries.get_submissions_with_tech_requirements(self.event))
            all_submissions = set(
                queries.get_submissions_with_tech_requirements(self.event, include_sensitive=True)
            )

        self.assertEqual(non_sensitive, {first})
        self.assertEqual(all_submissions, {first, second})

    def test_all_speakers(self):
        with scope(event=self.event):
            speakers = queries.get_all_speakers(self.event)

        self.assertEqual(len(speakers), 5)

        speaker_names = [s.user.name for s in speakers]
        self.assertIn('Richard Khan', speaker_names)
        self.assertNotIn('Donna Bailey', speaker_names)

        with scope(event=self.event):
            submission = Submission.objects.get(state=SubmissionStates.REJECTED)
            submission.pending_state = SubmissionStates.ACCEPTED
            submission.save()

            speakers = queries.get_all_speakers(self.event)

        self.assertEqual(len(speakers), 6)

    def test_arrived_speakers(self):
        with scope(event=self.event):
            tammy = SpeakerProfile.objects.get(id=2)
            tammy.has_arrived = True
            tammy.save()

            speakers = queries.get_arrived_speakers(self.event)

        self.assertEqual(len(speakers), 1)
        self.assertEqual(speakers[0].user.name, 'Tammy Wong')

    def test_slots_missing_speakers(self):
        timeframe = timedelta(hours=2)

        with scope(event=self.event):
            slots = queries.get_slots_missing_speakers(self.event, timeframe)

        self.assertEqual(len(slots), 2)

        with scope(event=self.event):
            for speaker in slots[0].submission.speakers.all():
                speaker.has_arrived = True
                speaker.save()

            slots = queries.get_slots_missing_speakers(self.event, timeframe)

        self.assertEqual(len(slots), 1)

    def test_slots_missing_speakers_multi(self):
        with scope(event=self.event):
            slots = queries.get_slots_missing_speakers(self.event)

        self.assertEqual(len(slots), 5)

        with scope(event=self.event):
            for slot in slots:
                if slot.submission.speakers.count() == 1:
                    speaker = slot.submission.speakers.first()
                    speaker.has_arrived = True
                    speaker.save()

            slots = queries.get_slots_missing_speakers(self.event)

        self.assertEqual(len(slots), 1)

        with scope(event=self.event):
            changes_count = 0

            for speaker in slots[0].submission.speakers.all():
                if not speaker.has_arrived:
                    speaker.has_arrived = True
                    speaker.save()
                    changes_count += 1

            slots = queries.get_slots_missing_speakers(self.event)

        self.assertEqual(len(slots), 0)
        self.assertEqual(changes_count, 1)

    def test_slots_without_recording(self):
        with scope(event=self.event):
            slots = queries.get_slots_without_recording(self.event)

        self.assertEqual(len(slots), 2)

        timeframe = timedelta(hours=2)
        with scope(event=self.event):
            slots = queries.get_slots_without_recording(self.event, timeframe)

        self.assertEqual(len(slots), 1)

    def test_talks_for_speakers(self):
        with scope(event=self.event):
            kelly = SpeakerProfile.objects.get(id=1)
            adam = SpeakerProfile.objects.get(id=4)
            talks = queries.talks_for_speakers([kelly, adam], self.event)

        self.assertEqual(len(talks), 2)
        self.assertEqual(len(talks[kelly]), 1)
        self.assertEqual(talks[kelly][0].title, 'Re-contextualized 5thgeneration help-desk')
        self.assertEqual(len(talks[adam]), 2)

    def test_first_slot_for_speakers(self):
        with scope(event=self.event):
            kelly = SpeakerProfile.objects.get(id=1)
            adam = SpeakerProfile.objects.get(id=4)
            slots = queries.first_slot_for_speakers([kelly, adam], self.event)

        self.assertEqual(len(slots), 2)
        self.assertEqual(slots[kelly].id, 13)
        self.assertEqual(slots[adam].id, 16)

    def test_talks_in_other_events(self):
        with scopes_disabled():
            # Do a new query to get an independent reference
            new_event = Event.objects.get(id=self.event.id)
            new_event.pk = None
            new_event.name = '{"en": "SamAwareCon 2"}'
            new_event.slug = 'samawarecon-2'
            new_event.save()

            new_schedule = Schedule.objects.get(id=self.event.current_schedule.id)
            new_schedule.pk = None
            new_schedule.event = new_event
            new_schedule.save()

            old_submission = Submission.objects.get(id=1, event=self.event)
            new_submission = Submission.objects.get(id=1, event=self.event)
            new_submission.pk = None
            new_submission.event = new_event
            new_submission.code = old_submission.code[::-1]
            new_submission.review_code = old_submission.review_code[::-1]
            new_submission.save()
            new_submission.speakers.set(old_submission.speakers.all())

            new_slot = TalkSlot.objects.get(submission=old_submission, schedule=self.event.wip_schedule)
            new_slot.pk = None
            new_slot.schedule = new_schedule
            new_slot.submission = new_submission
            new_slot.save()

            speaker = old_submission.speakers.first()

        with scope(event=self.event):
            talks = queries.get_talks_in_other_events(speaker, self.event)

            self.assertEqual(len(talks), 1)
            self.assertEqual(talks[0], new_submission)


class UnreleasedChangesTest(SamawareTestCase):
    def test_moved(self):
        with scope(event=self.event):
            submission_1 = Submission.objects.get(id=1, event=self.event)
            submission_2 = Submission.objects.get(id=2, event=self.event)
            changes_1 = queries.get_unreleased_changes_for_submission(submission_1)
            changes_2 = queries.get_unreleased_changes_for_submission(submission_2)

        self.assertEqual(len(changes_1), 0)
        self.assertEqual(len(changes_2), 0)

        with scope(event=self.event):
            slot_1 = TalkSlot.objects.get(submission=submission_1, schedule=self.event.wip_schedule)
            slot_2 = TalkSlot.objects.get(submission=submission_2, schedule=self.event.wip_schedule)

            slot_1.start, slot_2.start = slot_2.start, slot_1.start
            slot_1.end, slot_2.end = slot_2.end, slot_1.end
            slot_1.save()
            slot_2.save()

            # Schedule changes are cached by pretalx, so drop the result computed above
            cache.clear()

            # Do new queries to re-evaluate all cached properties down the member hierarchy
            submission_1 = Submission.objects.get(id=1, event=self.event)
            submission_2 = Submission.objects.get(id=2, event=self.event)

            changes_1 = queries.get_unreleased_changes_for_submission(submission_1)
            changes_2 = queries.get_unreleased_changes_for_submission(submission_2)

        self.assertEqual(len(changes_1), 1)
        self.assertEqual(len(changes_2), 1)

    def test_canceled(self):
        with scope(event=self.event):
            submission_1 = Submission.objects.get(id=1, event=self.event)
            slot = TalkSlot.objects.get(submission=submission_1, schedule=self.event.wip_schedule)
            slot.delete()

            submission_1 = Submission.objects.get(id=1, event=self.event)
            submission_2 = Submission.objects.get(id=2, event=self.event)
            changes_1 = queries.get_unreleased_changes_for_submission(submission_1)
            changes_2 = queries.get_unreleased_changes_for_submission(submission_2)

        self.assertEqual(len(changes_1), 1)
        self.assertEqual(len(changes_2), 0)

    def test_new(self):
        with scope(event=self.event):
            canceled_submission = Submission.objects.get(state=SubmissionStates.CANCELED, event=self.event)
            rejected_submission = Submission.objects.get(state=SubmissionStates.REJECTED, event=self.event)

            slot = TalkSlot.objects.get(submission=canceled_submission, schedule=self.event.current_schedule)
            slot.pk = None
            slot.schedule = self.event.wip_schedule
            slot.submission = rejected_submission
            slot.save()

            rejected_submission.state = SubmissionStates.CONFIRMED
            rejected_submission.save()

            canceled_submission = Submission.objects.get(id=canceled_submission.id)
            rejected_submission = Submission.objects.get(id=rejected_submission.id)
            canceled_changes = queries.get_unreleased_changes_for_submission(canceled_submission)
            rejected_changes = queries.get_unreleased_changes_for_submission(rejected_submission)

        self.assertEqual(len(canceled_changes), 1)
        self.assertEqual(len(rejected_changes), 1)
