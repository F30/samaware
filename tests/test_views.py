import csv
import io
from datetime import timedelta
from unittest.mock import patch

from django.test import Client, modify_settings
from django.urls import reverse
from django.utils import timezone
from django_scopes import scope, scopes_disabled
from pretalx.common.models.log import ActivityLog
from pretalx.person.models import SpeakerProfile
from pretalx.person.models.user import User
from pretalx.schedule.models import TalkSlot
from pretalx.submission.models import Submission, SubmissionStates

from samaware.models import SpeakerCareMessage, TechRequirement, TechRequirementComment
from samaware.signals import samaware_above_orga_page, samaware_below_orga_page

from .lib import SamawareTestCase


class ViewsTestCase(SamawareTestCase):
    def setUp(self):
        super().setUp()

        self.client = Client()
        self.admin = User.objects.get(email='admin@example.org')
        self.client.force_login(self.admin)


class TechRequirementsTestMixin:
    """
    Helpers for tests that work with Tech Requirements, to be combined with ViewsTestCase.
    """

    def setUp(self):
        super().setUp()

        with scope(event=self.event):
            self.submission = Submission.objects.get(id=1, event=self.event)
            self.stm = self.event.teams.get(name='Stage Management')
            self.voc = self.event.teams.get(name='VOC')

    def add_requirement(self, **kwargs):
        defaults = {
            'event': self.event,
            'author': self.admin,
            'submission': self.submission,
            'team': self.stm,
            'title': 'Couches',
            'text': 'We are gonna need 42 couches on stage.',
        }
        defaults.update(kwargs)
        with scope(event=self.event):
            return TechRequirement.objects.create(**defaults)

    def login_as_stm_user(self):
        """
        Switch to a user with access to SamAware, but without access to sensitive Tech Requirements.
        """
        self.stm_user = User.objects.get(email='stage@example.org')
        self.client.force_login(self.stm_user)

    def grant_sensitive_access(self):
        with scope(event=self.event):
            self.event.samaware_settings.sensitive_requirement_teams.add(self.stm)

    def set_slot_start(self, start, submission=None):
        with scope(event=self.event):
            slot = TalkSlot.objects.get(
                submission=submission or self.submission, schedule=self.event.wip_schedule
            )
            slot.start = start
            slot.end = start + timedelta(minutes=30)
            slot.save()


class DashboardTest(TechRequirementsTestMixin, ViewsTestCase):
    def setUp(self):
        super().setUp()

        self.path = reverse('plugins:samaware:dashboard', kwargs={'event': self.event.slug})

    def test_dashboard(self):
        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(len(response.context['total_speakers']), 5)
        self.assertEqual(len(response.context['slots_missing_speakers']), 2)

        # htmx requires this, see comment in "views.py" for details
        self.assertIn("script-src 'self' 'unsafe-eval'", response.headers['Content-Security-Policy'])

    def test_tech_requirements(self):
        with scope(event=self.event):
            soon, past, later, dropped = Submission.objects.filter(event=self.event).order_by('pk')[:4]

        now = timezone.now()
        for submission, start, status in (
            (soon, timedelta(hours=2), TechRequirement.Status.NEW),
            (past, timedelta(hours=-2), TechRequirement.Status.NEEDS_INFO),
            (later, timedelta(hours=10), TechRequirement.Status.NEEDS_INFO),
            (dropped, timedelta(hours=1), TechRequirement.Status.WONT_DO),
        ):
            self.set_slot_start(now + start, submission)
            self.add_requirement(submission=submission, status=status)

        # Counts exclude past talks and Won't do
        response = self.client.get(self.path)
        self.assertEqual(len(response.context['tech_requirements']), 2)
        self.assertEqual(len(response.context['tech_requirements_4h']), 1)
        self.assertEqual(len(response.context['tech_requirements_needs_info']), 1)

    def test_sensitive_requirements(self):
        with scope(event=self.event):
            submission = self.event.talks.filter(do_not_record=True).first()
        self.set_slot_start(timezone.now() + timedelta(hours=1), submission)
        secret = self.add_requirement(
            submission=submission, sensitive=True, status=TechRequirement.Status.NEEDS_INFO
        )
        self.login_as_stm_user()

        response = self.client.get(self.path)
        for key in ('tech_requirements', 'tech_requirements_4h', 'tech_requirements_needs_info'):
            self.assertNotIn(secret, response.context[key])
        # Hidden Requirements must not hide the Talk from the "no recording, no requirement" list
        self.assertIn(
            submission, [slot.submission for slot in response.context['no_recording_no_requirement_slots']]
        )

        self.grant_sensitive_access()
        response = self.client.get(self.path)
        for key in ('tech_requirements', 'tech_requirements_4h', 'tech_requirements_needs_info'):
            self.assertIn(secret, response.context[key])
        self.assertNotIn(
            submission, [slot.submission for slot in response.context['no_recording_no_requirement_slots']]
        )


class TalkOverviewTest(TechRequirementsTestMixin, ViewsTestCase):
    def setUp(self):
        super().setUp()

        with scope(event=self.event):
            self.speaker = self.submission.speakers.first()

        self.path = reverse(
            'plugins:samaware:talk_overview', kwargs={'event': self.event.slug, 'code': self.submission.code}
        )

    # Minification breaks matching for the exact HTML markup in the response
    @modify_settings(MIDDLEWARE={'remove': 'django_minify_html.middleware.MinifyHtmlMiddleware'})
    def test_overview(self):
        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 200)

        self.assertTrue(response.context['submission_is_confirmed'])
        self.assertEqual(len(response.context['submission_unreleased_changes']), 0)
        self.assertEqual(len(response.context['submission_wip_slots']), 1)
        self.assertEqual(len(response.context['other_event_talks'][self.speaker]), 0)

        self.assertContains(response, 'Being streamed/recorded')
        self.assertContains(response, 'Mark as arrived')

        arrived_url = reverse(
            'plugins:samaware:speaker_toggle_arrived',
            kwargs={'event': self.submission.event.slug, 'code': self.speaker.code},
        )
        self.assertContains(response, f'<form action="{arrived_url}"')

    def test_unreleased_changes(self):
        with scope(event=self.event):
            slot = TalkSlot.objects.get(submission=self.submission, schedule=self.event.wip_schedule)
            slot.start = slot.start + timedelta(minutes=15)
            slot.end = slot.end + timedelta(minutes=15)
            slot.save()

            self.submission.do_not_record = True
            self.submission.save()

        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(len(response.context['submission_unreleased_changes']), 1)
        self.assertContains(response, 'unreleased schedule changes')

        self.assertContains(response, 'Not being streamed/recorded')

    def test_canceled(self):
        with scope(event=self.event):
            submission = Submission.objects.get(state=SubmissionStates.CANCELED, event=self.event)

        path = reverse(
            'plugins:samaware:talk_overview', kwargs={'event': self.event.slug, 'code': submission.code}
        )
        response = self.client.get(path)

        self.assertEqual(response.status_code, 200)

        self.assertFalse(response.context['submission_is_confirmed'])
        self.assertContains(response, 'not in state confirmed')

    def test_irrelevant_submission(self):
        with scope(event=self.event):
            submission = Submission.objects.get(pk=7, event=self.event)

        path = reverse(
            'plugins:samaware:talk_overview', kwargs={'event': self.event.slug, 'code': submission.code}
        )
        response = self.client.get(path)

        self.assertEqual(response.status_code, 404)

    def test_irrelevant_submission_with_requirement(self):
        with scope(event=self.event):
            submission = Submission.objects.get(pk=7, event=self.event)
        self.add_requirement(submission=submission)

        path = reverse(
            'plugins:samaware:talk_overview', kwargs={'event': self.event.slug, 'code': submission.code}
        )
        response = self.client.get(path)

        self.assertEqual(response.status_code, 200)

    def test_tech_requirements_listed(self):
        first = self.add_requirement()
        second = self.add_requirement(
            title='Microphones', status=TechRequirement.Status.WONT_DO, sensitive=True
        )

        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 200)
        # Every Requirement is listed, including Won't do, in the model's default order
        self.assertEqual(list(response.context['tech_requirements']), [first, second])
        self.assertContains(response, 'Couches')
        self.assertContains(response, 'Microphones')
        self.assertContains(response, 'samaware-requirement-status-wont_do')
        # Sensitive marking is applied to the entry
        self.assertContains(response, 'samaware-sensitive')

    def test_tech_requirements_empty(self):
        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['tech_requirements']), 0)
        self.assertContains(response, 'None')
        self.assertNotContains(response, 'samaware-requirement-list')

    def test_tech_requirement_add_link(self):
        response = self.client.get(self.path)

        create_url = reverse('plugins:samaware:tech_requirement_create', kwargs={'event': self.event.slug})
        self.assertContains(response, f'{create_url}?submission={self.submission.code}')

    def test_sensitive_requirement(self):
        self.add_requirement(sensitive=True, title='Secret requirement')
        self.login_as_stm_user()

        self.assertNotContains(self.client.get(self.path), 'Secret requirement')

        self.grant_sensitive_access()
        self.assertContains(self.client.get(self.path), 'Secret requirement')

    def test_rejected_submission_with_sensitive_requirement(self):
        with scope(event=self.event):
            rejected = Submission.objects.get(pk=7, event=self.event)
        self.add_requirement(submission=rejected, sensitive=True, title='Rejected secret')
        path = reverse(
            'plugins:samaware:talk_overview', kwargs={'event': self.event.slug, 'code': rejected.code}
        )
        notes_path = reverse(
            'plugins:samaware:internal_notes_fragment',
            kwargs={'event': self.event.slug, 'code': rejected.code},
        )
        self.login_as_stm_user()

        self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.get(notes_path).status_code, 404)

        self.grant_sensitive_access()
        self.assertEqual(self.client.get(path).status_code, 200)
        self.assertEqual(self.client.get(notes_path).status_code, 200)


class SpeakerToggleArrivedTest(ViewsTestCase):
    def setUp(self):
        super().setUp()
        with scope(event=self.event):
            self.speaker = self.event.submissions.get(pk=1).speakers.first()
        self.path = reverse(
            'plugins:samaware:speaker_toggle_arrived',
            kwargs={'event': self.event.slug, 'code': self.speaker.code.lower()},
        )

    def test_toggle_and_log(self):
        for arrived, action in ((True, 'pretalx.speaker.arrived'), (False, 'pretalx.speaker.unarrived')):
            self.assertEqual(self.client.post(self.path).status_code, 204)
            with scope(event=self.event):
                self.speaker.refresh_from_db()
                self.assertEqual(self.speaker.has_arrived, arrived)
            with scopes_disabled():
                log = ActivityLog.objects.get(action_type=action, object_id=self.speaker.user_id)
                self.assertEqual(log.content_object, self.speaker.user)
                self.assertEqual(log.person, self.admin)
                self.assertEqual(log.data, {'event': self.event.slug})

    def test_irrelevant_and_unknown_speaker(self):
        with scope(event=self.event):
            speaker = self.event.submissions.get(pk=7).speakers.first()
        for code in (speaker.code, 'UNKNOWN'):
            path = reverse(
                'plugins:samaware:speaker_toggle_arrived', kwargs={'event': self.event.slug, 'code': code}
            )
            self.assertEqual(self.client.post(path).status_code, 404)
        with scope(event=self.event):
            speaker.refresh_from_db()
            self.assertFalse(speaker.has_arrived)


class MissingSpeakersListTest(ViewsTestCase):
    def setUp(self):
        super().setUp()
        self.path = reverse('plugins:samaware:missing_speakers', kwargs={'event': self.event.slug})

    def test_upcoming_off(self):
        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 200)
        with scope(event=self.event):
            self.assertEqual(len(response.context['slots']), 5)

            for slot in response.context['slots']:
                for profile in slot.submission.speakers.all():
                    profile.has_arrived = True
                    profile.save()

        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 200)
        with scope(event=self.event):
            self.assertEqual(len(response.context['slots']), 0)

    def test_upcoming_on(self):
        response = self.client.get(self.path + '?upcoming=on')

        self.assertEqual(response.status_code, 200)
        with scope(event=self.event):
            self.assertEqual(len(response.context['slots']), 2)


class NoRecordingListTest(TechRequirementsTestMixin, ViewsTestCase):
    def setUp(self):
        super().setUp()
        self.path = reverse('plugins:samaware:no_recording', kwargs={'event': self.event.slug})

    def test_default(self):
        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['slots']), 2)

    def test_upcoming(self):
        response = self.client.get(self.path + '?upcoming=on')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['slots']), 1)

    def test_no_requirement(self):
        response = self.client.get(self.path + '?no_requirement=on')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['slots']), 2)

        with scope(event=self.event):
            submission = self.event.talks.filter(do_not_record=True).first()
        requirement = self.add_requirement(submission=submission, status=TechRequirement.Status.WONT_DO)

        # A "Won't do" Requirement doesn't count
        response = self.client.get(self.path + '?no_requirement=on')
        self.assertEqual(len(response.context['slots']), 2)

        with scope(event=self.event):
            requirement.status = TechRequirement.Status.NEW
            requirement.save()

        response = self.client.get(self.path + '?no_requirement=on')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['slots']), 1)

    def test_no_requirement_sensitive(self):
        with scope(event=self.event):
            submission = self.event.talks.filter(do_not_record=True).first()
        self.add_requirement(submission=submission, sensitive=True)
        self.login_as_stm_user()

        # Sensitive Requirements the user cannot see don't count
        response = self.client.get(self.path + '?no_requirement=on')
        self.assertIn(submission, [slot.submission for slot in response.context['slots']])

        self.grant_sensitive_access()
        response = self.client.get(self.path + '?no_requirement=on')
        self.assertNotIn(submission, [slot.submission for slot in response.context['slots']])


class TechRequirementListTest(TechRequirementsTestMixin, ViewsTestCase):
    def setUp(self):
        super().setUp()

        self.path = reverse('plugins:samaware:tech_requirement_list', kwargs={'event': self.event.slug})

        with scope(event=self.event):
            self.submissions = list(Submission.objects.filter(event=self.event).order_by('pk')[:7])

        self.set_slot_start(timezone.now() + timedelta(hours=2), self.submissions[0])
        self.set_slot_start(timezone.now() - timedelta(hours=2), self.submissions[1])
        self.set_slot_start(timezone.now() + timedelta(hours=10), self.submissions[2])
        self.set_slot_start(timezone.now() + timedelta(hours=1), self.submissions[3])

        self.upcoming_stm = self.add_requirement(
            submission=self.submissions[0], team=self.stm, title='Upcoming stage management req'
        )
        self.past_stm = self.add_requirement(
            submission=self.submissions[1], team=self.stm, title='Past stage management req'
        )
        self.voc_req = self.add_requirement(submission=self.submissions[2], team=self.voc, title='VOC req')
        self.no_team = self.add_requirement(submission=self.submissions[3], team=None, title='No team req')
        self.wont_do = self.add_requirement(
            submission=self.submissions[4],
            team=self.stm,
            title='Dropped',
            status=TechRequirement.Status.WONT_DO,
        )
        self.sensitive = self.add_requirement(
            submission=self.submissions[0],
            team=self.voc,
            title='Secret',
            sensitive=True,
            status=TechRequirement.Status.NEW,
        )

    def titles(self, response):
        return {r.title for r in response.context['requirements']}

    def is_checked(self, response, name):
        form = response.context['filter_form']
        self.assertIn(name, form.fields)
        return form.cleaned_data[name]

    def get_as(self, email, query=''):
        user = User.objects.get(email=email)
        client = Client()
        client.force_login(user)
        return client.get(self.path + query)

    def test_defaults_hide_wont_do_and_past(self):
        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.titles(response), {'Upcoming stage management req', 'VOC req', 'No team req', 'Secret'}
        )
        self.assertTrue(self.is_checked(response, 'only_future'))

    def test_filtered_without_only_future_shows_past(self):
        response = self.client.get(self.path + '?filtered=1')

        self.assertEqual(response.status_code, 200)
        self.assertIn('Past stage management req', self.titles(response))
        self.assertNotIn('Dropped', self.titles(response))

    def test_upcoming_without_filtered_keeps_defaults(self):
        response = self.client.get(self.path + '?upcoming=on')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.titles(response), {'Upcoming stage management req', 'Secret', 'No team req'})

    def test_own_teams_for_stage_manager(self):
        response = self.get_as('stage@example.org')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.titles(response), {'Upcoming stage management req'})
        self.assertTrue(self.is_checked(response, 'own_teams'))

    def test_own_teams_for_voc_member(self):
        response = self.get_as('voc@example.org')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.titles(response), {'Upcoming stage management req', 'VOC req', 'Secret'})

    def test_unchecking_own_teams_shows_all_teams(self):
        response = self.get_as('stage@example.org', '?filtered=1&only_future=on')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.titles(response), {'Upcoming stage management req', 'VOC req', 'No team req'})

    def test_team_overrides_own_teams(self):
        response = self.get_as('stage@example.org', f'?team={self.voc.pk}')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.titles(response), {'VOC req'})

    def test_own_teams_option_absent_for_admin(self):
        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 200)
        self.assertNotIn('own_teams', response.context['filter_form'].fields)
        self.assertIn('No team req', self.titles(response))

    def test_team_filter(self):
        response = self.client.get(self.path + f'?filtered=1&team={self.stm.pk}')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.titles(response), {'Upcoming stage management req', 'Past stage management req'}
        )

    def test_room_filter(self):
        with scope(event=self.event):
            room = self.event.rooms.first()

        response = self.client.get(self.path + f'?filtered=1&only_future=on&room={room.pk}')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['requirements']), 4)

        response = self.client.get(self.path + '?filtered=1&only_future=on&room=0')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.titles(response), set())

    def test_status_filter(self):
        response = self.client.get(self.path + '?filtered=1&status=wont_do')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.titles(response), {'Dropped'})

    def test_upcoming_filter(self):
        response = self.client.get(self.path + '?filtered=1&only_future=on&upcoming=on')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.titles(response), {'Upcoming stage management req', 'Secret', 'No team req'})

    def test_sensitive_row_class(self):
        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'samaware-sensitive even')

    def test_sensitive_hidden_without_access(self):
        self.login_as_stm_user()
        response = self.client.get(self.path + '?filtered=1')
        self.assertNotIn(self.sensitive, response.context['requirements'])

        self.grant_sensitive_access()
        response = self.client.get(self.path + '?filtered=1')
        self.assertIn(self.sensitive, response.context['requirements'])


class TechRequirementDetailTest(TechRequirementsTestMixin, ViewsTestCase):
    def setUp(self):
        super().setUp()

        self.stm_user = User.objects.get(email='stage@example.org')
        self.voc_user = User.objects.get(email='voc@example.org')

    def add_comment(self, requirement, author=None, text='A comment.'):
        with scope(event=self.event):
            comment = TechRequirementComment.objects.create(
                requirement=requirement,
                author=author or self.admin,
                text=text,
            )
        return comment

    def detail_path(self, requirement):
        return reverse(
            'plugins:samaware:tech_requirement_detail',
            kwargs={'event': self.event.slug, 'pk': requirement.pk},
        )

    def status_path(self, requirement):
        return reverse(
            'plugins:samaware:tech_requirement_status',
            kwargs={'event': self.event.slug, 'pk': requirement.pk},
        )

    def comment_path(self, requirement):
        return reverse(
            'plugins:samaware:tech_requirement_comment',
            kwargs={'event': self.event.slug, 'pk': requirement.pk},
        )

    def comment_delete_path(self, comment):
        return reverse(
            'plugins:samaware:tech_requirement_comment_delete',
            kwargs={'event': self.event.slug, 'pk': comment.pk},
        )

    def test_detail_renders_text_comments_dropdown_and_sensitive(self):
        requirement = self.add_requirement(sensitive=True)
        first = self.add_comment(requirement, text='First comment.')
        second = self.add_comment(requirement, author=self.voc_user, text='Second comment.')

        response = self.client.get(self.detail_path(requirement))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'We are gonna need 42 couches on stage.')
        self.assertContains(response, 'First comment.')
        self.assertContains(response, 'Second comment.')
        comments = list(response.context['comments'])
        self.assertEqual(comments, [first, second])
        self.assertContains(response, 'submission-state-dropdown')
        self.assertContains(response, 'samaware-sensitive')

    def test_status_post(self):
        requirement = self.add_requirement(status=TechRequirement.Status.PROCESSED)

        response = self.client.post(self.status_path(requirement), {'status': TechRequirement.Status.NEW})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.detail_path(requirement))
        with scope(event=self.event):
            requirement.refresh_from_db()
        self.assertEqual(requirement.status, TechRequirement.Status.NEW)

    def test_comment_create(self):
        requirement = self.add_requirement(status=TechRequirement.Status.PROCESSED)
        response = self.client.post(self.comment_path(requirement), {'text': 'Please add chairs.'})

        with scope(event=self.event):
            comment = requirement.comments.get()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.detail_path(requirement) + f'#comment-{comment.pk}')
        self.assertEqual(comment.author, self.admin)
        self.assertEqual(comment.text, 'Please add chairs.')
        with scope(event=self.event):
            requirement.refresh_from_db()
        self.assertEqual(requirement.status, TechRequirement.Status.PROCESSED)

    def test_comment_create_empty_text(self):
        requirement = self.add_requirement()
        response = self.client.post(self.comment_path(requirement), {'text': ''}, follow=True)

        with scope(event=self.event):
            self.assertFalse(requirement.comments.exists())
        messages = [str(message) for message in response.context['messages']]
        self.assertTrue(any('could not be saved' in message for message in messages))

    def test_comment_delete_author(self):
        requirement = self.add_requirement()
        comment = self.add_comment(requirement, author=self.stm_user)
        client = Client()
        client.force_login(self.stm_user)

        response = client.get(self.comment_delete_path(comment))
        self.assertEqual(response.status_code, 200)
        response = client.post(self.comment_delete_path(comment))
        self.assertEqual(response.status_code, 302)
        with scope(event=self.event):
            self.assertFalse(requirement.comments.exists())

    def test_comment_delete_admin(self):
        requirement = self.add_requirement()
        comment = self.add_comment(requirement, author=self.stm_user)
        response = self.client.post(self.comment_delete_path(comment))
        self.assertEqual(response.status_code, 302)
        with scope(event=self.event):
            self.assertFalse(requirement.comments.exists())

    def test_comment_delete_other_user_gets_404(self):
        requirement = self.add_requirement()
        comment = self.add_comment(requirement, author=self.admin)
        client = Client()
        client.force_login(self.stm_user)
        response = client.post(self.comment_delete_path(comment))
        self.assertEqual(response.status_code, 404)
        with scope(event=self.event):
            self.assertTrue(requirement.comments.exists())

    def test_no_automatic_change_message(self):
        requirement = self.add_requirement(status=TechRequirement.Status.PROCESSED)
        response = self.client.post(
            self.status_path(requirement), {'status': TechRequirement.Status.NEW}, follow=True
        )
        messages = [str(message) for message in response.context['messages']]
        self.assertFalse(any('automatically changed' in message for message in messages))

        response = self.client.post(self.comment_path(requirement), {'text': 'A comment.'}, follow=True)
        messages = [str(message) for message in response.context['messages']]
        self.assertFalse(any('automatically changed' in message for message in messages))

    def test_late_change_warning_on_status_change(self):
        requirement = self.add_requirement(status=TechRequirement.Status.PROCESSED)
        for status in (
            TechRequirement.Status.NEW,
            TechRequirement.Status.NEEDS_INFO,
            TechRequirement.Status.UPDATED,
        ):
            with self.subTest(status=status):
                response = self.client.post(self.status_path(requirement), {'status': status}, follow=True)
                messages = [str(message) for message in response.context['messages']]
                self.assertTrue(
                    any('This talk starts in less than 24 hours' in message for message in messages)
                )

    def test_late_change_warning_not_on_processed_or_wont_do(self):
        requirement = self.add_requirement(status=TechRequirement.Status.NEW)
        for status in (TechRequirement.Status.PROCESSED, TechRequirement.Status.WONT_DO):
            with self.subTest(status=status):
                response = self.client.post(self.status_path(requirement), {'status': status}, follow=True)
                messages = [str(message) for message in response.context['messages']]
                self.assertFalse(
                    any('This talk starts in less than 24 hours' in message for message in messages)
                )

    def test_late_change_warning_on_comment(self):
        for status in (TechRequirement.Status.PROCESSED, TechRequirement.Status.WONT_DO):
            with self.subTest(status=status):
                requirement = self.add_requirement(status=status)
                response = self.client.post(
                    self.comment_path(requirement), {'text': 'A comment.'}, follow=True
                )
                messages = [str(message) for message in response.context['messages']]
                self.assertTrue(
                    any('This talk starts in less than 24 hours' in message for message in messages)
                )

    def test_sensitive_direct_access(self):
        requirement = self.add_requirement(sensitive=True)
        self.login_as_stm_user()
        comment = self.add_comment(requirement, author=self.stm_user)

        for name, path, methods in (
            ('detail', self.detail_path(requirement), ('get',)),
            ('status', self.status_path(requirement), ('post',)),
            ('comment', self.comment_path(requirement), ('post',)),
            ('comment_delete', self.comment_delete_path(comment), ('get', 'post')),
        ):
            for method in methods:
                with self.subTest(name=name, method=method):
                    self.assertEqual(getattr(self.client, method)(path).status_code, 404)

        self.grant_sensitive_access()
        self.assertEqual(self.client.get(self.detail_path(requirement)).status_code, 200)
        self.assertEqual(self.client.get(self.comment_delete_path(comment)).status_code, 200)


class TechRequirementEditTest(TechRequirementsTestMixin, ViewsTestCase):
    def setUp(self):
        super().setUp()

        self.create_path = reverse(
            'plugins:samaware:tech_requirement_create', kwargs={'event': self.event.slug}
        )

    def update_path(self, requirement):
        return reverse(
            'plugins:samaware:tech_requirement_update',
            kwargs={'event': self.event.slug, 'pk': requirement.pk},
        )

    def delete_path(self, requirement):
        return reverse(
            'plugins:samaware:tech_requirement_delete',
            kwargs={'event': self.event.slug, 'pk': requirement.pk},
        )

    def post_data(self, requirement=None, **kwargs):
        data = {
            'submission': requirement.submission.pk if requirement else self.submission.pk,
            'team': requirement.team.pk if requirement and requirement.team else self.stm.pk,
            'title': requirement.title if requirement else 'Couches',
            'text': requirement.text if requirement else 'We are gonna need 42 couches on stage.',
        }
        data.update(kwargs)
        return data

    def test_create(self):
        response = self.client.get(self.create_path)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('object', response.context)

        response = self.client.post(
            self.create_path,
            {
                'submission': self.submission.pk,
                'team': self.stm.pk,
                'title': 'Couches',
                'text': 'We are gonna need 42 couches on stage.',
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)

        with scope(event=self.event):
            requirement = self.event.tech_requirements.get()

        self.assertEqual(requirement.author, self.admin)
        self.assertEqual(requirement.status, TechRequirement.Status.NEW)
        self.assertEqual(requirement.team, self.stm)
        self.assertFalse(requirement.sensitive)
        self.assertEqual(requirement.title, 'Couches')
        self.assertEqual(requirement.text, 'We are gonna need 42 couches on stage.')

    def test_create_initial_submission(self):
        response = self.client.get(self.create_path + f'?submission={self.submission.code}')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['form'].fields['submission'].initial, self.submission)

    def test_create_without_configured_teams(self):
        with scope(event=self.event):
            self.event.samaware_settings.requirement_teams.clear()

        response = self.client.get(self.create_path)
        self.assertContains(response, 'No teams are configured for Tech Requirements.')
        self.assertContains(response, 'Configure teams in SamAware settings')

        client = Client()
        client.force_login(User.objects.get(email='stage@example.org'))
        response = client.get(self.create_path)
        self.assertContains(response, 'Ask an event organiser')
        self.assertNotContains(response, 'Configure teams in SamAware settings')

    def test_delete(self):
        requirement = self.add_requirement()
        path = self.delete_path(requirement)

        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        with scope(event=self.event):
            self.assertTrue(self.event.tech_requirements.exists())

        response = self.client.post(path)
        self.assertEqual(response.status_code, 302)
        with scope(event=self.event):
            self.assertFalse(self.event.tech_requirements.exists())

    def test_multiple_requirements_for_one_talk(self):
        first = self.add_requirement(title='Couches')
        second = self.add_requirement(title='Power', team=self.voc)
        self.client.post(
            self.update_path(first),
            self.post_data(first, text='We are gonna need > 9000 couches on stage.'),
            follow=True,
        )
        with scope(event=self.event):
            requirements = list(self.submission.tech_requirements.all())
        self.assertEqual(len(requirements), 2)
        self.assertEqual(requirements[0].pk, first.pk)
        self.assertEqual(requirements[1].pk, second.pk)
        self.assertEqual(requirements[0].status, TechRequirement.Status.NEW)

    def test_automatic_status_update_on_content_change(self):
        requirement = self.add_requirement(status=TechRequirement.Status.PROCESSED)
        response = self.client.post(
            self.update_path(requirement),
            self.post_data(requirement, text='We are gonna need > 9000 couches on stage.'),
            follow=True,
        )
        with scope(event=self.event):
            requirement.refresh_from_db()
        self.assertEqual(requirement.status, TechRequirement.Status.UPDATED)
        messages = [str(message) for message in response.context['messages']]
        self.assertIn(
            '<span>The status was automatically changed from <em>Processed</em> to <em>Updated</em> because '
            'the title or text was changed.</span>',
            messages,
        )

    def test_automatic_status_update_on_team_change(self):
        requirement = self.add_requirement(status=TechRequirement.Status.WONT_DO)
        response = self.client.post(
            self.update_path(requirement), self.post_data(requirement, team=self.voc.pk), follow=True
        )
        with scope(event=self.event):
            requirement.refresh_from_db()
        self.assertEqual(requirement.status, TechRequirement.Status.NEW)
        self.assertEqual(requirement.team, self.voc)
        messages = [str(message) for message in response.context['messages']]
        self.assertIn(
            '<span>The status was automatically changed from <em>Won&#x27;t do</em> to <em>New</em> because '
            'the team was changed.</span>',
            messages,
        )

    def test_no_automatic_status_message_on_sensitive_change(self):
        requirement = self.add_requirement(status=TechRequirement.Status.PROCESSED)
        response = self.client.post(
            self.update_path(requirement), self.post_data(requirement, sensitive='on'), follow=True
        )
        with scope(event=self.event):
            requirement.refresh_from_db()
        self.assertTrue(requirement.sensitive)
        messages = [str(message) for message in response.context['messages']]
        self.assertFalse(any('automatically changed' in message for message in messages))

    def test_late_change_warning_on_edit_form(self):
        requirement = self.add_requirement()

        response = self.client.get(self.update_path(requirement))
        self.assertContains(response, 'This talk starts in less than 24 hours')

    def test_late_change_warning_after_create(self):
        response = self.client.post(
            self.create_path,
            {
                'submission': self.submission.pk,
                'team': self.stm.pk,
                'title': 'Couches',
                'text': 'We are gonna need 42 couches on stage.',
            },
            follow=True,
        )
        messages = [str(message) for message in response.context['messages']]
        self.assertTrue(any('This talk starts in less than 24 hours' in message for message in messages))

    def test_late_change_warning_after_edit(self):
        requirement = self.add_requirement(status=TechRequirement.Status.PROCESSED)
        response = self.client.post(
            self.update_path(requirement),
            self.post_data(requirement, text='We are gonna need > 9000 couches on stage.'),
            follow=True,
        )
        messages = [str(message) for message in response.context['messages']]
        self.assertTrue(any('This talk starts in less than 24 hours' in message for message in messages))

    def test_late_change_warning_on_delete(self):
        requirement = self.add_requirement()
        path = self.delete_path(requirement)

        response = self.client.get(path)
        self.assertContains(response, 'This talk starts in less than 24 hours')

        response = self.client.post(path, follow=True)
        messages = [str(message) for message in response.context['messages']]
        self.assertTrue(any('This talk starts in less than 24 hours' in message for message in messages))

    def test_sensitive_direct_access(self):
        requirement = self.add_requirement(sensitive=True)
        self.login_as_stm_user()

        for method in ('get', 'post'):
            for path in (self.update_path(requirement), self.delete_path(requirement)):
                with self.subTest(path=path, method=method):
                    self.assertEqual(getattr(self.client, method)(path).status_code, 404)

        self.grant_sensitive_access()
        self.assertEqual(self.client.get(self.update_path(requirement)).status_code, 200)

    def test_sensitive_field_requires_access(self):
        requirement = self.add_requirement()
        data = self.post_data(requirement, sensitive='on')
        self.login_as_stm_user()

        self.assertNotIn('sensitive', self.client.get(self.create_path).context['form'].fields)
        self.assertNotIn('sensitive', self.client.get(self.update_path(requirement)).context['form'].fields)

        self.assertEqual(self.client.post(self.create_path, data).status_code, 302)
        self.assertEqual(self.client.post(self.update_path(requirement), data).status_code, 302)
        with scope(event=self.event):
            self.assertFalse(self.event.tech_requirements.filter(sensitive=True).exists())

        self.grant_sensitive_access()
        self.assertIn('sensitive', self.client.get(self.update_path(requirement)).context['form'].fields)
        self.assertEqual(self.client.post(self.update_path(requirement), data).status_code, 302)
        with scope(event=self.event):
            requirement.refresh_from_db()
        self.assertTrue(requirement.sensitive)


class TechRequirementExportPageTest(TechRequirementsTestMixin, ViewsTestCase):
    def setUp(self):
        super().setUp()

        self.path = reverse('plugins:samaware:tech_requirement_export', kwargs={'event': self.event.slug})
        self.csv_path = reverse(
            'plugins:samaware:tech_requirement_export_csv', kwargs={'event': self.event.slug}
        )

    def test_default_page_has_bare_download_link(self):
        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['download_url'], self.csv_path)
        self.assertContains(response, self.csv_path)

    def test_download_link_preserves_filters(self):
        query = f'?team={self.stm.pk}&include_sensitive=on'

        response = self.client.get(self.path + query)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['download_url'], self.csv_path + query)

    def test_include_sensitive_field_requires_access(self):
        self.login_as_stm_user()
        response = self.client.get(self.path)
        self.assertNotIn('include_sensitive', response.context['filter_form'].fields)

        self.grant_sensitive_access()
        response = self.client.get(self.path)
        self.assertIn('include_sensitive', response.context['filter_form'].fields)


class TechRequirementExportTest(TechRequirementsTestMixin, ViewsTestCase):
    HEADER = [
        'Talk code',
        'Talk title',
        'Start',
        'Room',
        'Title',
        'Team',
        'Status',
        'Text',
        'Updated',
        'Comments',
        'Latest comment',
        'Sensitive',
        'Author',
        'URL',
    ]

    def setUp(self):
        super().setUp()

        self.path = reverse(
            'plugins:samaware:tech_requirement_export_csv', kwargs={'event': self.event.slug}
        )

        with scope(event=self.event):
            self.submissions = list(Submission.objects.filter(event=self.event).order_by('pk')[:5])

        self.set_slot_start(timezone.now() + timedelta(hours=2), self.submissions[0])
        self.set_slot_start(timezone.now() - timedelta(hours=2), self.submissions[1])
        # The fixture schedules every Submission, so remove the WIP slot to leave this one unscheduled
        with scope(event=self.event):
            wip_slots = TalkSlot.objects.filter(submission=self.submissions[2])
            wip_slots.filter(schedule=self.event.wip_schedule).delete()

        self.upcoming_stm = self.add_requirement(
            submission=self.submissions[0], team=self.stm, title='Upcoming stage management req'
        )
        self.past_stm = self.add_requirement(
            submission=self.submissions[1], team=self.stm, title='Past stage management req'
        )
        self.voc_req = self.add_requirement(submission=self.submissions[0], team=self.voc, title='VOC req')
        # Unscheduled talk, no team and no author
        self.bare = self.add_requirement(
            submission=self.submissions[2], team=None, author=None, title='Bare req'
        )
        self.wont_do = self.add_requirement(
            submission=self.submissions[3],
            team=self.stm,
            title='Dropped',
            status=TechRequirement.Status.WONT_DO,
        )
        self.sensitive = self.add_requirement(
            submission=self.submissions[0],
            team=self.voc,
            title='Secret',
            sensitive=True,
        )

    def get_rows(self, query='', client=None):
        response = (client or self.client).get(self.path + query)
        content = response.content.decode('utf-8-sig')
        rows = list(csv.reader(io.StringIO(content)))
        return response, rows[1:]

    def row_for(self, rows, title):
        return next(row for row in rows if row[4] == title)

    def titles(self, rows):
        return {row[4] for row in rows}

    def test_response_is_csv_attachment(self):
        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'text/csv; charset=utf-8')
        self.assertIn('attachment; filename="', response['Content-Disposition'])
        self.assertIn(f'{self.event.slug}-tech-requirements-', response['Content-Disposition'])
        self.assertTrue(response['Content-Disposition'].endswith('.csv"'))

    def test_header(self):
        response = self.client.get(self.path)

        header = next(csv.reader(io.StringIO(response.content.decode('utf-8-sig'))))
        self.assertEqual(header, self.HEADER)

    def test_defaults_include_past_and_wont_do_but_not_sensitive(self):
        _response, rows = self.get_rows()

        self.assertEqual(
            self.titles(rows),
            {'Upcoming stage management req', 'Past stage management req', 'VOC req', 'Bare req', 'Dropped'},
        )
        row = self.row_for(rows, 'Upcoming stage management req')
        detail_url = reverse(
            'plugins:samaware:tech_requirement_detail',
            kwargs={'event': self.event.slug, 'pk': self.upcoming_stm.pk},
        )
        self.assertEqual(row[13], f'http://testserver{detail_url}')

    def test_include_sensitive(self):
        _response, rows = self.get_rows('?include_sensitive=on')

        self.assertIn('Secret', self.titles(rows))
        self.assertEqual(self.row_for(rows, 'Secret')[11], 'yes')
        self.assertEqual(self.row_for(rows, 'VOC req')[11], 'no')

    def test_team_filter(self):
        _response, rows = self.get_rows(f'?team={self.stm.pk}')

        self.assertEqual(
            self.titles(rows), {'Upcoming stage management req', 'Past stage management req', 'Dropped'}
        )

    def test_status_filter(self):
        _response, rows = self.get_rows('?status=wont_do')

        self.assertEqual(self.titles(rows), {'Dropped'})
        self.assertEqual(rows[0][6], "Won't do")

    def test_own_teams(self):
        stage_client = Client()
        stage_client.force_login(User.objects.get(email='stage@example.org'))

        _response, rows = self.get_rows('?own_teams=on', client=stage_client)

        self.assertEqual(
            self.titles(rows), {'Upcoming stage management req', 'Past stage management req', 'Dropped'}
        )

    def test_comment_count_and_latest_comment(self):
        with scope(event=self.event):
            older = TechRequirementComment.objects.create(
                requirement=self.upcoming_stm, author=self.admin, text='Older'
            )
            newer = TechRequirementComment.objects.create(
                requirement=self.upcoming_stm, author=self.admin, text='Newer'
            )
            # `created` is auto-set, so update it directly to make the order deterministic
            now = timezone.now()
            TechRequirementComment.objects.filter(pk=older.pk).update(created=now - timedelta(days=3))
            TechRequirementComment.objects.filter(pk=newer.pk).update(created=now - timedelta(days=1))
            newer.refresh_from_db()

        _response, rows = self.get_rows()

        row = self.row_for(rows, 'Upcoming stage management req')
        self.assertEqual(row[9], '2')
        self.assertEqual(row[10], timezone.localtime(newer.created).strftime('%Y-%m-%d %H:%M'))
        self.assertEqual(self.row_for(rows, 'VOC req')[9:11], ['0', ''])

    def test_missing_values_are_empty(self):
        _response, rows = self.get_rows()

        row = self.row_for(rows, 'Bare req')
        self.assertEqual(row[2], '')  # Start
        self.assertEqual(row[3], '')  # Room
        self.assertEqual(row[5], '')  # Team
        self.assertEqual(row[12], '')  # Author

    def test_sensitive_requires_access(self):
        self.login_as_stm_user()
        _response, rows = self.get_rows('?include_sensitive=on&filtered=1')
        self.assertNotIn('Secret', self.titles(rows))

        self.grant_sensitive_access()
        _response, rows = self.get_rows('?include_sensitive=on&filtered=1')
        self.assertIn('Secret', self.titles(rows))


class CareMessageTest(ViewsTestCase):
    def setUp(self):
        super().setUp()

        with scope(event=self.event):
            self.submission = Submission.objects.get(id=1, event=self.event)
            self.speaker = self.submission.speakers.first()

    def add_message(self):
        with scope(event=self.event):
            message = SpeakerCareMessage(
                event=self.event,
                author=self.admin,
                speaker=self.speaker,
                text='This is an important announcement.',
            )
            message.save()

        return message

    def test_list(self):
        path = reverse('plugins:samaware:care_message_list', kwargs={'event': self.event.slug})

        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['care_messages']), 0)

        self.add_message()

        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)

        self.assertEqual(len(response.context['care_messages']), 1)
        self.assertEqual(response.context['care_messages'][0].speaker, self.speaker)
        self.assertEqual(len(response.context['table'].speaker_talks[self.speaker]), 1)
        self.assertEqual(response.context['table'].speaker_talks[self.speaker][0], self.submission)
        self.assertEqual(
            response.context['table'].speaker_first_slots[self.speaker].submission, self.submission
        )

    def test_list_sort(self):
        self.add_message()

        with scope(event=self.event):
            speaker_2 = SpeakerProfile.objects.get(id=4)
            message_2 = SpeakerCareMessage(
                event=self.event,
                author=self.admin,
                speaker=speaker_2,
                text='Another very important announcement.',
            )
            message_2.save()

        path = reverse('plugins:samaware:care_message_list', kwargs={'event': self.event.slug})

        response = self.client.get(path + '?sort=-first_start')
        self.assertEqual(response.status_code, 200)

        self.assertEqual(len(response.context['table'].data), 2)
        self.assertGreater(
            response.context['table'].speaker_first_slots[response.context['table'].data[0].speaker].start,
            response.context['table'].speaker_first_slots[response.context['table'].data[1].speaker].start,
        )
        self.assertEqual(response.context['table'].data[0].text, 'Another very important announcement.')
        self.assertEqual(response.context['table'].data[1].text, 'This is an important announcement.')

    def test_create(self):
        path = reverse('plugins:samaware:care_message_create', kwargs={'event': self.event.slug})

        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('object', response.context)

        text = 'Lorem ipsum dolor sit amet, consetetur sadipscing elitr.'
        response = self.client.post(path, {'speaker': self.speaker.pk, 'text': text})
        self.assertEqual(response.status_code, 302)

        with scope(event=self.event):
            messages = self.event.speaker_care_messages.all()

        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].speaker, self.speaker)
        self.assertEqual(messages[0].text, text)
        self.assertEqual(messages[0].author, self.admin)

    def test_create_initial(self):
        path = reverse('plugins:samaware:care_message_create', kwargs={'event': self.event.slug})

        response = self.client.get(path + f'?speaker={self.speaker.code}')
        self.assertEqual(response.status_code, 200)

        self.assertNotIn('object', response.context)
        self.assertEqual(response.context['form'].fields['speaker'].initial, self.speaker)

    def test_update(self):
        message = self.add_message()

        path = reverse(
            'plugins:samaware:care_message_update', kwargs={'event': self.event.slug, 'pk': message.pk}
        )

        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['object'], message)

        text = 'Lorem ipsum dolor sit amet, consetetur sadipscing elitr.'
        response = self.client.post(path, {'speaker': message.speaker.pk, 'text': text})
        self.assertEqual(response.status_code, 302)

        with scope(event=self.event):
            messages = self.event.speaker_care_messages.all()

        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].text, text)

    def test_delete(self):
        message = self.add_message()

        path = reverse(
            'plugins:samaware:care_message_delete', kwargs={'event': self.event.slug, 'pk': message.pk}
        )

        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)

        with scope(event=self.event):
            messages = self.event.speaker_care_messages.all()

        self.assertEqual(len(messages), 1)

        response = self.client.post(path)
        self.assertEqual(response.status_code, 302)

        with scope(event=self.event):
            messages = self.event.speaker_care_messages.all()

        self.assertEqual(len(messages), 0)

    def test_talk_overview(self):
        self.add_message()
        with scope(event=self.event):
            submission = Submission.objects.filter(event=self.event, speakers=self.speaker).first()

        path = reverse(
            'plugins:samaware:talk_overview', kwargs={'event': self.event.slug, 'code': submission.code}
        )
        response = self.client.get(path)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['speaker_care_messages']), 1)
        self.assertContains(response, 'Speaker Care Message available')

    def test_speaker_page(self):
        message = self.add_message()

        path = reverse('orga:speakers.view', kwargs={'event': self.event.slug, 'code': self.speaker.code})
        response = self.client.get(path)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Speaker Care Message available')
        self.assertContains(response, message.text)

    def test_submission_page(self):
        message = self.add_message()

        path = reverse(
            'orga:submissions.content.view', kwargs={'event': self.event.slug, 'code': self.submission.code}
        )
        response = self.client.get(path)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Speaker Care Message available')
        self.assertContains(response, message.text)

    def test_unrelated_page(self):
        message = self.add_message()

        path = reverse('orga:submissions.list', kwargs={'event': self.event.slug})
        response = self.client.get(path)

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Speaker Care Message available')
        self.assertNotContains(response, message.text)

    def test_no_messages(self):
        path = reverse('orga:speakers.view', kwargs={'event': self.event.slug, 'code': self.speaker.code})
        response = self.client.get(path)

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Speaker Care Message available')


class SearchFragmentTest(ViewsTestCase):
    def setUp(self):
        super().setUp()
        self.path = reverse('plugins:samaware:search_fragment', kwargs={'event': self.event.slug})

    def test_no_query(self):
        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 200)
        submissions = response.context['submissions']
        self.assertEqual(len(submissions), 6)
        self.assertEqual(
            {submission.code for submission in submissions},
            {'DKL7LY', 'H7HMGF', 'RZ9R3S', 'JZXYDM', 'M89B9Q', 'CMYQK9'},
        )

    def test_submission_query(self):
        response = self.client.get(self.path + '?query=ReCiPrOcAl')

        self.assertEqual(response.status_code, 200)

        self.assertEqual(len(response.context['submissions']), 1)
        self.assertEqual(response.context['submissions'][0].code, 'H7HMGF')

    def test_speaker_query(self):
        response = self.client.get(self.path + '?query=richard')

        self.assertEqual(response.status_code, 200)

        self.assertEqual(len(response.context['submissions']), 1)
        self.assertEqual(response.context['submissions'][0].code, 'M89B9Q')

    def test_dropped_submission_query(self):
        response = self.client.get(self.path + '?query=moratorium')

        self.assertEqual(response.status_code, 200)
        self.assertEqual([submission.code for submission in response.context['submissions']], ['CMYQK9'])
        self.assertEqual(response.context['submissions'][0].wip_slots, [])

    def test_irrelevant_submission(self):
        response = self.client.get(self.path + '?query=horizontal')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['submissions']), 0)

    def test_multiple_slots(self):
        with scope(event=self.event):
            submission = Submission.objects.get(id=1, event=self.event)
            submission.slot_count = 2
            submission.save()

            slots = list(
                TalkSlot.objects.filter(submission=submission, schedule=self.event.wip_schedule).order_by(
                    'pk'
                )
            )
            first_slot = slots[0]
            second_slot = (
                slots[1]
                if len(slots) > 1
                else TalkSlot.objects.create(submission=submission, schedule=self.event.wip_schedule)
            )
            second_slot.start = first_slot.start + timedelta(hours=1)
            second_slot.end = second_slot.start + timedelta(minutes=30)
            second_slot.room = first_slot.room
            second_slot.save()

        response = self.client.get(self.path + f'?query={submission.title}')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['submissions']), 1)
        wip_slots = response.context['submissions'][0].wip_slots
        self.assertEqual(len(wip_slots), 2)
        self.assertEqual(wip_slots, sorted(wip_slots, key=lambda slot: slot.start))


class InternalNotesFragmentTest(ViewsTestCase):
    def setUp(self):
        super().setUp()

        with scope(event=self.event):
            self.submission = Submission.objects.get(id=1, event=self.event)

        self.path = reverse(
            'plugins:samaware:internal_notes_fragment',
            kwargs={'event': self.event.slug, 'code': self.submission.code},
        )

    def test_get(self):
        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(response.context['object'], self.submission)
        self.assertContains(response, 'Internal Notes')
        self.assertContains(response, '<form')

    def test_irrelevant_submission(self):
        with scope(event=self.event):
            submission = Submission.objects.get(pk=7, event=self.event)
            original_notes = submission.internal_notes

        path = reverse(
            'plugins:samaware:internal_notes_fragment',
            kwargs={'event': self.event.slug, 'code': submission.code},
        )
        self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.post(path, {'internal_notes': 'Should not be saved'}).status_code, 404)

        with scope(event=self.event):
            submission.refresh_from_db()
        self.assertEqual(submission.internal_notes, original_notes)

    def test_post(self):
        note = 'Hello from the otter slide'
        response = self.client.post(self.path, {'internal_notes': note})

        self.assertEqual(response.status_code, 200)

        self.assertContains(response, note)
        self.assertNotContains(response, '<form')

        with scope(event=self.event):
            submission = Submission.objects.get(id=self.submission.id)

        self.assertEqual(submission.internal_notes, note)


class SettingsTest(ViewsTestCase):
    def setUp(self):
        super().setUp()

        self.path = reverse('plugins:samaware:settings', kwargs={'event': self.event.slug})

    def test_lists_only_applicable_teams(self):
        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 200)
        fields = response.context['form'].fields
        self.assertEqual(list(fields), ['access_teams', 'sensitive_requirement_teams', 'requirement_teams'])
        for field in fields.values():
            names = list(field.queryset.values_list('name', flat=True))
            self.assertEqual(names, ["Speakers' Desk", 'Stage Management', 'VOC'])

    def test_save_selection(self):
        with scope(event=self.event):
            stm = self.event.teams.get(name='Stage Management')
            voc = self.event.teams.get(name='VOC')

        response = self.client.post(
            self.path,
            {
                'access_teams': [stm.pk],
                'sensitive_requirement_teams': [stm.pk],
                'requirement_teams': [voc.pk],
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)

        with scope(event=self.event):
            access = list(self.event.samaware_settings.access_teams.all())
            sensitive = list(self.event.samaware_settings.sensitive_requirement_teams.all())
            selected = list(self.event.samaware_settings.requirement_teams.all())

        self.assertEqual(access, [stm])
        self.assertEqual(sensitive, [stm])
        self.assertEqual(selected, [voc])
        self.assertNotIn(stm, selected)

    def test_reject_sensitive_team_without_access(self):
        with scope(event=self.event):
            stm = self.event.teams.get(name='Stage Management')
            # `voc` has `can_change_submissions=True`, which is still rejected unless in `access_teams`
            voc = self.event.teams.get(name='VOC')

        response = self.client.post(
            self.path,
            {'sensitive_requirement_teams': [stm.pk, voc.pk], 'requirement_teams': [voc.pk]},
        )

        self.assertEqual(response.status_code, 200)
        errors = str(response.context['form'].errors['sensitive_requirement_teams'])
        self.assertIn('Stage Management', errors)
        self.assertIn('VOC', errors)

        with scope(event=self.event):
            self.assertEqual(list(self.event.samaware_settings.sensitive_requirement_teams.all()), [])


class OrgaPageSignalsTest(TechRequirementsTestMixin, ViewsTestCase):
    def submission_path(self, submission=None, url_name='submissions.content.view'):
        submission = submission or self.submission
        return reverse('orga:' + url_name, kwargs={'event': self.event.slug, 'code': submission.code})

    def talk_overview_url(self, submission):
        return reverse(
            'plugins:samaware:talk_overview',
            kwargs={'event': self.event.slug, 'code': submission.code},
        )

    def test_submission_content_signal(self):
        response = self.client.get(self.submission_path())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.talk_overview_url(self.submission))
        self.assertContains(response, 'Show in SamAware')
        self.assertContains(response, 'SamAware Tech Requirements')
        self.assertContains(response, 'No Tech Requirements')
        self.assertContains(response, 'tech-requirements/new?submission=' + self.submission.code)

        requirement = self.add_requirement(sensitive=True)
        response = self.client.get(self.submission_path())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, requirement.title)
        self.assertContains(response, 'samaware-requirement-status-new')
        self.assertContains(response, 'samaware-sensitive-badge')

    def test_submission_signals_stay_off_unrelated_pages(self):
        reviews_response = self.client.get(self.submission_path(url_name='submissions.reviews'))
        self.assertEqual(reviews_response.status_code, 200)
        self.assertNotContains(reviews_response, 'SamAware Tech Requirements')

        list_response = self.client.get(reverse('orga:submissions.list', kwargs={'event': self.event.slug}))
        self.assertEqual(list_response.status_code, 200)
        self.assertNotContains(list_response, 'SamAware Tech Requirements')
        self.assertNotContains(list_response, 'Show in SamAware')

    def test_rejected_submission(self):
        with scope(event=self.event):
            submission = Submission.objects.get(id=7, event=self.event)

        response = self.client.get(self.submission_path(submission))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Show in SamAware')
        self.assertNotContains(response, 'tech-requirements/new?submission=')

    def test_rejected_submission_with_requirement(self):
        with scope(event=self.event):
            submission = Submission.objects.get(id=7, event=self.event)

        requirement = self.add_requirement(submission=submission, title='Retained requirement')
        response = self.client.get(self.submission_path(submission))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Show in SamAware')
        self.assertNotContains(response, 'tech-requirements/new?submission=')
        self.assertContains(response, requirement.title)

    def test_speaker_single_talk(self):
        with scope(event=self.event):
            submission = Submission.objects.get(id=1, event=self.event)
            speaker = submission.speakers.first()

        path = reverse('orga:speakers.view', kwargs={'event': self.event.slug, 'code': speaker.code})
        response = self.client.get(path)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.talk_overview_url(submission))
        self.assertNotContains(response, 'samaware-talk-overview-dropdown')

    def test_speaker_multiple_talks(self):
        with scope(event=self.event):
            submissions = list(Submission.objects.filter(id__in=(4, 5), event=self.event).order_by('id'))
            speaker = submissions[0].speakers.first()

        path = reverse('orga:speakers.view', kwargs={'event': self.event.slug, 'code': speaker.code})
        response = self.client.get(path)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'samaware-talk-overview-dropdown')
        for submission in submissions:
            self.assertContains(response, self.talk_overview_url(submission))

    def test_submission_signals_require_permission(self):
        response = self.client.get(self.submission_path())

        with patch.object(response.wsgi_request.user, 'has_perm', return_value=False):
            button_html = samaware_above_orga_page(None, response.wsgi_request)
            requirements_html = samaware_below_orga_page(None, response.wsgi_request)

        self.assertEqual(button_html, '')
        self.assertEqual(requirements_html, '')

    def test_rejected_submission_with_sensitive_requirement(self):
        with scope(event=self.event):
            submission = Submission.objects.get(id=7, event=self.event)
        self.add_requirement(submission=submission, sensitive=True, title='Rejected secret')
        path = self.submission_path(submission)
        request = self.client.get(path).wsgi_request
        self.login_as_stm_user()
        request.user = self.stm_user

        with scope(event=self.event):
            self.assertNotIn('Rejected secret', str(samaware_below_orga_page(None, request)))
            self.assertNotIn('Show in SamAware', str(samaware_above_orga_page(None, request)))

            self.grant_sensitive_access()
            self.stm_user.permission_cache.clear()
            self.assertIn('Rejected secret', str(samaware_below_orga_page(None, request)))
            self.assertIn('Show in SamAware', str(samaware_above_orga_page(None, request)))
