from datetime import UTC, date, datetime

from django.contrib.staticfiles import finders
from django.core.exceptions import ObjectDoesNotExist
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.templatetags.static import static
from django.test import Client, TransactionTestCase
from django.urls import reverse
from pretalx.person.models.user import User

from .lib import SamawareTestCase

# ruff: noqa: SLF001


class MigrationTestCase(TransactionTestCase):
    """
    Base class for migration tests: Subclasses set `migrate_from` / `migrate_to` and create their test data
    in `setUp()` after calling `super().setUp()`, which migrates to `migrate_from`.
    """

    migrate_from = None
    migrate_to = None

    def setUp(self):
        super().setUp()
        self._migrate_to(self.migrate_from)

    def tearDown(self):
        # MigrationExecutor changes the schema for the whole test database
        # Return it to the project's latest migration state for the next test
        self._migrate_to(*MigrationExecutor(connection).loader.graph.leaf_nodes())
        super().tearDown()

    @staticmethod
    def _apps_at(target):
        # Historical models for the target samaware migration, but with all other apps (pretalx) in their
        # latest state, which is what the actual database schema looks like
        loader = MigrationExecutor(connection).loader
        nodes = [node for node in loader.graph.leaf_nodes() if node[0] != target[0]]
        return loader.project_state([*nodes, target]).apps

    @staticmethod
    def _migrate_to(*targets):
        MigrationExecutor(connection).migrate(list(targets))


class AlterSpeakercaremessageSpeakerTest(MigrationTestCase):
    """
    Regression tests for the "0005_alter_speakercaremessage_speaker" migration:
    Changing CareMessage.speaker from User to SpeakerProfile.
    """

    migrate_from = ('samaware', '0004_remove_samawaresettings_event_and_more')
    migrate_to = ('samaware', '0005_alter_speakercaremessage_speaker')

    def setUp(self):
        super().setUp()

        old_apps = self._apps_at(self.migrate_from)
        Event = old_apps.get_model('event', 'Event')
        User = old_apps.get_model('person', 'User')
        SpeakerProfile = old_apps.get_model('person', 'SpeakerProfile')
        CareMessage = old_apps.get_model('samaware', 'SpeakerCareMessage')  # noqa: N806

        self.event = Event._base_manager.create(
            name='Migration test event',
            slug='care-message-migration-test',
            date_from=date(2025, 1, 1),
            date_to=date(2025, 1, 2),
        )
        self.other_event = Event._base_manager.create(
            name='Other migration test event',
            slug='care-message-migration-test-other',
            date_from=date(2025, 1, 1),
            date_to=date(2025, 1, 2),
        )
        self.user = User._base_manager.create(
            email='care-message-migration-test@example.test',
            name='Migration test speaker',
            password='!',  # noqa: S106
        )

        # An unrelated profile consumes a profile ID before the matching ones
        # It also verifies that the mapping uses both user and event
        self.unrelated_profile = SpeakerProfile._base_manager.create(
            event_id=self.event.pk,
            user_id=None,
            code='MIGRTEST1',
        )
        self.profile = SpeakerProfile._base_manager.create(
            event_id=self.event.pk,
            user_id=self.user.pk,
            code='MIGRTEST2',
        )
        self.other_event_profile = SpeakerProfile._base_manager.create(
            event_id=self.other_event.pk,
            user_id=self.user.pk,
            code='MIGRTEST3',
        )
        self.message = CareMessage._base_manager.create(
            event_id=self.event.pk,
            speaker_id=self.user.pk,
            text='Please contact the organizer.',
        )
        self.message_pk = self.message.pk
        self.profile_pk = self.profile.pk
        self.user_pk = self.user.pk
        self.event_pk = self.event.pk

    def test_successful_migration(self):
        self._migrate_to(self.migrate_to)

        new_apps = self._apps_at(self.migrate_to)
        CareMessage = new_apps.get_model('samaware', 'SpeakerCareMessage')  # noqa: N806
        message = CareMessage._base_manager.get(pk=self.message_pk)

        self.assertEqual(message.speaker_id, self.profile_pk)
        self.assertNotEqual(message.speaker_id, self.user_pk)
        self.assertEqual(message.speaker.user_id, self.user_pk)
        self.assertEqual(message.speaker.event_id, self.event_pk)

    def test_migration_without_match(self):
        # Remove the matching profile while still on the old schema
        # The migration should fail rather than attach the message to some other event's profile or silently
        # lose its speaker association
        old_apps = self._apps_at(self.migrate_from)
        SpeakerProfile = old_apps.get_model('person', 'SpeakerProfile')
        SpeakerProfile._base_manager.filter(pk=self.profile_pk).delete()

        with self.assertRaises(ObjectDoesNotExist):
            self._migrate_to(self.migrate_to)

        # The failed migration should leave us at the pre-migration schema
        CareMessage = old_apps.get_model('samaware', 'SpeakerCareMessage')  # noqa: N806
        message = CareMessage._base_manager.get(pk=self.message_pk)
        self.assertEqual(message.speaker_id, self.user_pk)

        # Remove the orphaned message so that tearDown() can migrate forward again
        message.delete()


class TechRequirementsMigrationTest(MigrationTestCase):
    """
    Tech Riders become one Tech Requirement each (migrations 0006 to 0008).
    """

    migrate_from = ('samaware', '0005_alter_speakercaremessage_speaker')
    migrate_to = ('samaware', '0008_delete_techrider')

    def setUp(self):
        super().setUp()

        old_apps = self._apps_at(self.migrate_from)
        Event = old_apps.get_model('event', 'Event')
        SubmissionType = old_apps.get_model('submission', 'SubmissionType')
        Submission = old_apps.get_model('submission', 'Submission')
        User = old_apps.get_model('person', 'User')
        TechRider = old_apps.get_model('samaware', 'TechRider')

        event = Event._base_manager.create(
            name='Tech rider migration test event',
            slug='tech-rider-migration-test',
            date_from=date(2025, 1, 1),
            date_to=date(2025, 1, 2),
        )
        submission_type = SubmissionType._base_manager.create(event=event, name='Talk')
        submission = Submission._base_manager.create(
            event=event, submission_type=submission_type, title='Migration talk', code='MIGRT1'
        )
        author = User._base_manager.create(
            email='tech-rider-migration-test@example.test',
            name='Migration test author',
            password='!',  # noqa: S106
        )
        rider = TechRider._base_manager.create(
            event=event, submission=submission, author=author, text='We need couches.'
        )

        self.created = datetime(2025, 1, 1, 12, 0, tzinfo=UTC)
        self.updated = datetime(2025, 1, 1, 13, 0, tzinfo=UTC)
        TechRider._base_manager.filter(pk=rider.pk).update(created=self.created, updated=self.updated)

        self.submission_pk = submission.pk
        self.author_pk = author.pk

    def test_rider_becomes_requirement(self):
        self._migrate_to(self.migrate_to)

        TechRequirement = self._apps_at(self.migrate_to).get_model('samaware', 'TechRequirement')  # noqa: N806
        requirement = TechRequirement._base_manager.get()

        self.assertEqual(requirement.title, 'Tech Rider')
        self.assertEqual(requirement.text, 'We need couches.')
        self.assertEqual(requirement.status, 'new')
        self.assertIsNone(requirement.team_id)
        self.assertEqual(requirement.submission_id, self.submission_pk)
        self.assertEqual(requirement.author_id, self.author_pk)
        self.assertEqual(requirement.created, self.created)
        self.assertEqual(requirement.updated, self.updated)


class PretalxHtmxTest(SamawareTestCase):
    """
    We rely on pretalx shipping and including htmx instead of bundling our own copy.
    """

    htmx_path = 'vendored/htmx.min.js'

    def test_loaded_on_dashboard(self):
        client = Client()
        client.force_login(User.objects.get(email='admin@example.org'))

        response = client.get(reverse('plugins:samaware:dashboard', kwargs={'event': self.event.slug}))
        self.assertEqual(response.status_code, 200)

        self.assertContains(response, static(self.htmx_path))

    def test_static_file(self):
        htmx_file = finders.find(self.htmx_path)

        self.assertIsNotNone(htmx_file)
        with open(htmx_file, encoding='utf-8') as htmx_handle:
            self.assertIn('var htmx=', htmx_handle.read())
