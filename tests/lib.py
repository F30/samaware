from datetime import timedelta

from django.core.cache import cache
from django.core.management import call_command
from django.db.models import Min
from django.test import TestCase
from django.utils import timezone
from django_scopes import scopes_disabled
from pretalx.event.models import Event
from pretalx.schedule.models.slot import TalkSlot


class SamawareTestCase(TestCase):

    @classmethod
    def setUpClass(cls):
        # See also django-scopes docs, though the monkeypatch described there neither worked, nor appeared
        # necessary: https://github.com/raphaelm/django-scopes/blob/5ca2a14/README.md#testing
        with scopes_disabled():
            super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()

        call_command(
            'loaddata',
            'samaware.json',
            # Account for model fields that exist in one pretalx version, but not in others
            ignorenonexistent=True,
            skip_checks=True,
            verbosity=0,
        )

    def setUp(self):
        super().setUp()

        # Prevent pretalx's caching from interfering with our tests
        cache.clear()
        self.addCleanup(cache.clear)

        with scopes_disabled():
            self.event = Event.objects.get()
            slots_to_edit = TalkSlot.objects.filter(schedule__gt=1)

            earliest_start = slots_to_edit.aggregate(Min('start'))['start__min']
            offset = timezone.now() - earliest_start + timedelta(minutes=10)

            # Make all talks start today or tomorrow
            for slot in slots_to_edit:
                slot.start += offset
                slot.end += offset
                slot.save()
