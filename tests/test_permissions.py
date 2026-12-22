from django.contrib.auth.models import AnonymousUser
from django_scopes import scope, scopes_disabled
from pretalx.event.models import Event, Team
from pretalx.person.models import User

from .lib import SamawareTestCase


class AccessPermissionTest(SamawareTestCase):
    def setUp(self):
        super().setUp()

        with scopes_disabled():
            self.user = User.objects.create_user(email='agent@example.org', name='Speaker Care Agent')
            self.team = Team.objects.create(
                organiser=self.event.organiser, name='Speaker Care', all_events=True, can_create_events=True
            )
            self.team.members.add(self.user)
            self.settings = self.event.samaware_settings
            self.settings.access_teams.add(self.team)

    def test_selected_and_unselected_team(self):
        with scope(event=self.event):
            self.assertTrue(self.user.has_perm('samaware.access', self.event))
            self.settings.access_teams.clear()
            self.user.permission_cache.clear()
            self.assertFalse(self.user.has_perm('samaware.access', self.event))

    def test_team_limited_to_another_event(self):
        with scopes_disabled():
            other = Event.objects.get(pk=self.event.pk)
            other.pk = None
            other.slug = 'other-event'
            other.save()
            self.team.all_events = False
            self.team.save()
            self.team.limit_events.set([other])
            self.assertFalse(self.user.has_perm('samaware.access', self.event))

    def test_submission_and_speaker(self):
        with scope(event=self.event):
            submission = self.event.submissions.get(pk=1)
            speaker = submission.speakers.first()
            for obj in (submission, speaker):
                self.assertTrue(self.user.has_perm('samaware.access', obj))
            self.settings.access_teams.clear()
            self.user.permission_cache.clear()
            for obj in (submission, speaker):
                self.assertFalse(self.user.has_perm('samaware.access', obj))

    def test_speaker_has_no_access(self):
        with scope(event=self.event):
            submission = self.event.submissions.get(pk=1)
            speaker = submission.speakers.first()
            for obj in (self.event, submission, speaker):
                self.assertFalse(speaker.user.has_perm('samaware.access', obj))

    def test_anonymous_and_missing_event(self):
        with scope(event=self.event):
            self.assertFalse(AnonymousUser().has_perm('samaware.access', self.event))
            self.assertFalse(self.user.has_perm('samaware.access', None))
            self.assertFalse(self.user.has_perm('samaware.access', object()))

    def test_change_submissions_and_admin(self):
        with scopes_disabled():
            self.settings.access_teams.clear()
            editor = User.objects.create_user(email='editor@example.org', name='Editor')
            team = Team.objects.create(
                organiser=self.event.organiser, name='Editors', all_events=True, can_change_submissions=True
            )
            team.members.add(editor)
            admin = User.objects.create_user(email='administrator@example.org', name='Administrator')
            admin.is_administrator = True
            admin.save()
            self.assertTrue(editor.has_perm('samaware.access', self.event))
            self.assertTrue(admin.has_perm('samaware.access', self.event))
