from datetime import timedelta

from django.db import models
from django.db.models import OuterRef, Q, Subquery
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.timezone import localtime
from django.utils.translation import gettext_lazy as _
from django_scopes import ScopedManager
from pretalx.common.text.phrases import phrases
from pretalx.event.models import Event, Team
from pretalx.person.models import SpeakerProfile, User
from pretalx.schedule.models import TalkSlot
from pretalx.submission.models import Submission


class SamAwareSettings(models.Model):
    """
    Per-event settings for SamAware.
    Selects pretalx Teams with access, Teams with access to sensitive Tech Requirements, and Teams that can
    be assigned Tech Requirements.
    """

    event = models.OneToOneField(Event, related_name='samaware_settings', on_delete=models.CASCADE)
    # `related_name='+'` disables the reverse accessors, which aren't needed on Team
    access_teams = models.ManyToManyField(Team, blank=True, related_name='+')
    sensitive_requirement_teams = models.ManyToManyField(Team, blank=True, related_name='+')
    requirement_teams = models.ManyToManyField(Team, blank=True, related_name='+')

    objects = ScopedManager(event='event')

    def __str__(self):
        return f'SamAwareSettings(event={self.event.slug})'

    @classmethod
    def for_event(cls, event):
        settings, _created = cls.objects.get_or_create(event=event)
        return settings


class TechRequirementSlotQuerySet(models.QuerySet):
    """
    Filters for Tech Requirements, which rely on the annotations of `TechRequirementSlotManager`.
    """

    def future(self):
        """
        Keeps Tech Requirements whose talk hasn't ended yet, including running and unscheduled talks.
        """

        # Written without `exclude()`, which would drop the NULL `slot_end` of unscheduled talks
        return self.filter(Q(slot_end__isnull=True) | Q(slot_end__gte=timezone.now()))

    def active(self, timeframe=None):
        """
        Keeps Tech Requirements that aren't "Won't do" and whose talk isn't over yet, optionally only those
        whose talk starts within a specified timeframe from now.
        """

        requirements = self.exclude(status=TechRequirement.Status.WONT_DO).future()

        if timeframe is None:
            return requirements

        now = timezone.now()
        return requirements.filter(slot_start__gt=now, slot_start__lt=now + timeframe)


class TechRequirementSlotManager(models.Manager.from_queryset(TechRequirementSlotQuerySet)):
    """
    Annotates Tech Requirements with the start, end and room of their Submission's first scheduled WIP slot
    (all NULL for unscheduled Submissions) and orders them by start.
    """

    def get_queryset(self):
        # Unscheduled slots are excluded, so the picked slot doesn't depend on how the database sorts NULLs
        first_slot = TalkSlot.objects.filter(
            submission=OuterRef('submission'), schedule__version__isnull=True, start__isnull=False
        ).order_by('start', 'pk')

        return (
            super()
            .get_queryset()
            .annotate(
                slot_start=Subquery(first_slot.values('start')[:1]),
                slot_end=Subquery(first_slot.values('end')[:1]),
                slot_room_id=Subquery(first_slot.values('room_id')[:1]),
            )
            .order_by('slot_start', 'pk')
        )


class TechRequirement(models.Model):
    """
    A technical requirement for a talk, assigned to a pretalx Team selected in the SamAware settings.
    """

    class Status(models.TextChoices):
        NEW = 'new', _('New')
        NEEDS_INFO = 'needs_info', _('Needs info')
        PROCESSED = 'processed', _('Processed')
        UPDATED = 'updated', _('Updated')
        WONT_DO = 'wont_do', _("Won't do")

    LATE_CHANGE_TIMEFRAME = timedelta(hours=24)
    LATE_CHANGE_STATUSES = (Status.NEW, Status.NEEDS_INFO, Status.UPDATED)

    event = models.ForeignKey(Event, related_name='tech_requirements', on_delete=models.CASCADE)
    submission = models.ForeignKey(
        Submission, verbose_name=_('Submission'), related_name='tech_requirements', on_delete=models.CASCADE
    )
    team = models.ForeignKey(
        Team,
        verbose_name=_('Team'),
        # The team can be NULL for Requirements migrated from Tech Riders (which had no team) and after the
        # pretalx Team has been deleted
        null=True,
        blank=False,
        related_name='samaware_tech_requirements',
        on_delete=models.SET_NULL,
    )
    status = models.CharField(_('Status'), max_length=32, choices=Status, default=Status.NEW)
    title = models.CharField(_('Title'), max_length=200)
    text = models.TextField(_('Text'), help_text=phrases.base.use_markdown)
    sensitive = models.BooleanField(_('Sensitive'), default=False)
    author = models.ForeignKey(
        User,
        verbose_name=_('Author'),
        null=True,
        blank=False,
        related_name='authored_tech_requirements',
        on_delete=models.SET_NULL,
    )
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    # `objects` must stay the first (i.e. default) Manager
    objects = ScopedManager(event='event')
    with_slots = ScopedManager(event='event', _manager_class=TechRequirementSlotManager)

    class Meta:
        ordering = ('created', 'pk')

    def __str__(self):
        return f'TechRequirement(event={self.event.slug}, submission={self.submission}, title={self.title})'

    def get_absolute_url(self):
        return reverse(
            'plugins:samaware:tech_requirement_detail', kwargs={'event': self.event.slug, 'pk': self.pk}
        )

    def apply_edit_status(self, changed_fields):
        """
        Applies the automatic status rules after an edit, without saving.

        A changed team resets the status to "New" from any status. Otherwise, a changed title or text turns
        "Processed" and "Needs info" into "Updated". Anything else leaves the status unchanged.
        The method never saves and returns the previous status if it changed the status (else `None`), so the
        caller is responsible for telling the user about the automatic change.
        Manual status changes and comments never apply these rules.

        Args:
            changed_fields: Names of the fields changed by the edit.

        Returns:
            The previous status if the status was changed, otherwise `None`.
        """

        previous_status = self.status
        if 'team' in changed_fields:
            self.status = self.Status.NEW
        elif {'title', 'text'} & set(changed_fields) and self.status in (
            self.Status.PROCESSED,
            self.Status.NEEDS_INFO,
        ):
            self.status = self.Status.UPDATED

        return previous_status if self.status != previous_status else None

    def get_slot_start(self):
        """
        Returns the start of the Submission's first scheduled slot in the WIP Schedule, or `None`.
        """

        slot = (
            self.submission.slots.filter(schedule__version__isnull=True, start__isnull=False)
            .order_by('start', 'pk')
            .first()
        )
        return slot.start if slot else None

    def get_late_change_warning(self):
        """
        Returns a warning text if the talk starts within the late-change timeframe, otherwise `None`.
        """

        start = self.get_slot_start()
        now = timezone.now()
        if start is None or not now <= start < now + self.LATE_CHANGE_TIMEFRAME:
            return None

        return _(
            'This talk starts in less than 24 hours (at {start}). '
            'The responsible team might not notice this change in time, so please also inform them directly.'
        ).format(start=date_format(localtime(start), 'SHORT_DATETIME_FORMAT'))


class TechRequirementComment(models.Model):
    """
    A Markdown comment on a Tech Requirement.

    Comments can't be edited and are only added on the Requirement's detail page.
    """

    requirement = models.ForeignKey(TechRequirement, related_name='comments', on_delete=models.CASCADE)
    author = models.ForeignKey(
        User,
        verbose_name=_('Author'),
        null=True,
        blank=False,
        related_name='authored_tech_requirement_comments',
        on_delete=models.SET_NULL,
    )
    text = models.TextField(_('Comment'), help_text=phrases.base.use_markdown)
    created = models.DateTimeField(auto_now_add=True)

    objects = ScopedManager(event='requirement__event')

    class Meta:
        ordering = ('created', 'pk')

    def __str__(self):
        return f'TechRequirementComment(requirement={self.requirement_id}, author={self.author_id})'

    def can_be_deleted_by(self, user):
        return (self.author_id is not None and self.author_id == user.pk) or user.has_perm(
            'orga.change_settings', self.requirement.event
        )


class SpeakerCareMessage(models.Model):
    """
    Organizers' internal information on a speaker.

    Will be displayed prominently when accessing the speaker or their talks. Think something like: "When this
    person shows up, they need to contact XXX as soon as possbible!"

    Unlike Internal Notes, this:
      - Is bound to a speaker, not a Submission.
      - Is supposed to be shown "in your face".
    """

    event = models.ForeignKey(Event, related_name='speaker_care_messages', on_delete=models.CASCADE)
    speaker = models.ForeignKey(
        SpeakerProfile,
        verbose_name=_('Speaker'),
        related_name='speaker_care_messages',
        on_delete=models.CASCADE,
    )
    text = models.TextField(_('Text'))
    author = models.ForeignKey(
        User,
        verbose_name=_('Author'),
        null=True,
        related_name='authored_care_messages',
        on_delete=models.SET_NULL,
    )
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    objects = ScopedManager(event='event')

    def __str__(self):
        speaker_name = self.speaker.get_display_name()
        return f'SpeakerCareMessage(event={self.event.slug}, user={speaker_name})'

    def get_absolute_url(self):
        return reverse(
            'plugins:samaware:care_message_update', kwargs={'event': self.event.slug, 'pk': self.pk}
        )
