from itertools import chain

from django.db.models import Q
from django.utils import timezone
from django_scopes import scopes_disabled
from pretalx.event.models import Team
from pretalx.person.models import SpeakerProfile
from pretalx.schedule.models import TalkSlot
from pretalx.submission.models.submission import Submission, SubmissionManager, SubmissionStates

from .models import SamAwareSettings, TechRequirement


def get_accepted_submissions(event):
    """
    Returns accepted Submissions, approximating those in the WiP Schedule, but without looking at schedules.
    This follows pretalx's `update_talk_slots()` behavior.
    """

    return event.submissions.filter(
        Q(state__in=SubmissionStates.accepted_states) | Q(pending_state__in=SubmissionStates.accepted_states)
    )


def get_relevant_submissions(event, include_sensitive=False):
    """
    Returns the Submissions that are relevant to SamAware.

    These are Submissions that are:

    - accepted or confirmed (see `get_accepted_submissions()`),
    - publicly visible in a released Schedule version, or
    - have at least one Tech Requirement, in any status (excluding sensitive ones unless requested).

    Talks dropped since the last release are covered by the released Schedule criterion, because pretalx
    compares the WiP Schedule with the latest released one.
    """

    released_slots = TalkSlot.objects.filter(
        schedule__event=event,
        schedule__version__isnull=False,
        is_visible=True,
        room__isnull=False,
        start__isnull=False,
    )
    requirements = TechRequirement.objects.filter(event=event)
    if not include_sensitive:
        requirements = requirements.exclude(sensitive=True)

    return get_accepted_submissions(event) | event.submissions.filter(
        Q(pk__in=released_slots.values('submission')) | Q(pk__in=requirements.values('submission'))
    )


def get_event_teams(event):
    """
    Returns the pretalx Teams that apply to the given Event, ordered by name.
    """

    # `event.teams` can return duplicates for Teams with `all_events=True` that still have multiple
    # `limit_events` entries, because its query joins those entries even though they no longer restrict the
    # Team's Events
    return Team.objects.filter(pk__in=event.teams.values('pk')).order_by('name')


def get_access_teams(event):
    """
    Returns the Teams selected for access to SamAware that apply to the Event, ordered by name.
    """

    selected = SamAwareSettings.for_event(event).access_teams.all()
    return get_event_teams(event).filter(pk__in=selected.values('pk'))


def get_sensitive_requirement_teams(event):
    """
    Returns the Teams selected for access to sensitive Tech Requirements that apply to the Event and are also
    selected for access to SamAware, ordered by name.
    """

    settings = SamAwareSettings.for_event(event)
    selected = settings.sensitive_requirement_teams.all()
    access = settings.access_teams.all()
    return get_event_teams(event).filter(pk__in=access.values('pk')).filter(pk__in=selected.values('pk'))


def get_requirement_teams(event):
    """
    Returns the pretalx Teams selected for Tech Requirements in the Event's SamAware settings, restricted to
    Teams that apply to the Event, ordered by name.
    """

    selected = SamAwareSettings.for_event(event).requirement_teams.all()
    return get_event_teams(event).filter(pk__in=selected.values('pk'))


def get_submissions_with_tech_requirements(event, include_sensitive=False):
    """
    Returns the Submissions of the Event that have at least one Tech Requirement which isn't "Won't do",
    excluding sensitive ones unless requested.
    """

    requirements = TechRequirement.objects.filter(event=event).exclude(status=TechRequirement.Status.WONT_DO)
    if not include_sensitive:
        requirements = requirements.exclude(sensitive=True)
    return event.submissions.filter(pk__in=requirements.values('submission'))


def get_all_speakers(event):
    """
    Returns the SpeakerProfiles of all users who have an accepted talk in the current event.
    This is different from `event.speakers` because the latter only returns speakers from the current
    released schedule, whereas this considers the current submission states.
    """

    profiles = SpeakerProfile.objects.filter(submissions__in=get_accepted_submissions(event))

    return profiles.distinct()


def get_arrived_speakers(event):
    """
    Returns the SpeakerProfiles of all users who have an accepted talk in the current event and have been
    marked as arrived at the venue.
    """

    return get_all_speakers(event).filter(has_arrived=True)


def get_slots_missing_speakers(event, timeframe=None):
    """
    Returns TalkSlots that have speakers who have not yet been marked as arrived, optionally starting within
    a specified timeframe from now.
    """

    unarrived_speakers = SpeakerProfile.objects.filter(event=event, has_arrived=False)
    slots = event.wip_schedule.talks.filter(
        submission__speakers__in=unarrived_speakers, submission__state__in=SubmissionStates.accepted_states
    )
    slots = slots.distinct()

    if timeframe is None:
        return slots
    else:
        now = timezone.now()
        upcoming_threshold = now + timeframe
        return slots.filter(start__gt=now, start__lt=upcoming_threshold)


def get_slots_without_recording(event, timeframe=None):
    """
    Returns TalkSlots whose talk has "Don't record" set, optionally starting within a specified timeframe.
    """

    slots = event.wip_schedule.talks.filter(
        submission__do_not_record=True, submission__state__in=SubmissionStates.accepted_states
    )

    if timeframe is None:
        return slots
    else:
        now = timezone.now()
        upcoming_threshold = now + timeframe

        return slots.filter(start__gt=now, start__lt=upcoming_threshold)


def get_unreleased_changes_for_submission(submission):
    """
    Returns a list of changes for the given talk between the current WiP Schedule and the previous
    (released) one.
    """

    schedule_changes = submission.event.wip_schedule.changes

    # Contains TalkSlots
    new_changes = filter(lambda s: s.submission == submission, schedule_changes['new_talks'])
    # Contains TalkSlots
    canceled_changes = filter(lambda s: s.submission == submission, schedule_changes['canceled_talks'])
    # Contains dicts containing the submission
    moved_changes = filter(lambda d: d['submission'] == submission, schedule_changes['moved_talks'])

    return list(chain(new_changes, canceled_changes, moved_changes))


def talks_for_speakers(speakers, event):
    """
    Given an iterable of speakers (SpeakerProfiles), returns a dict with the talks (Submissions) from an
    event's current WiP Schedule per speaker.
    """

    slots = event.wip_schedule.talks.select_related('submission').prefetch_related('submission__speakers')

    return {
        speaker: [slot.submission for slot in slots.filter(submission__speakers=speaker)]
        for speaker in speakers
    }


def first_slot_for_speakers(speakers, event):
    """
    Given an iterable of speakers (SpeakerProfiles), returns a dict with the first talk TalkSlot from an
    event's current WiP Schedule per speaker. The first TalkSlot is the one scheduled for the earliest start
    time.
    """

    slots = (
        event.wip_schedule.talks.order_by('start')
        .select_related('submission')
        .prefetch_related('submission__speakers')
    )
    return {speaker: slots.filter(submission__speakers=speaker).first() for speaker in speakers}


def get_talks_in_other_events(speaker, event):
    """
    Returns a list of accepted Submissions where the User of the given SpeakerProfile is among the speakers,
    across all public Events from the current pretalx instance.
    To avoid having to deal with permissions on the other Events, we limit ourselves to talks that are
    visible in a published Schedule.
    """

    class AllEventsSubmission(Submission):
        """
        Proxy Model for `pretalx.submission.models.Submission` which overwrites the default Manager with
        one *not* scoped to an Event.
        """

        objects = SubmissionManager()

        class Meta:
            proxy = True

    with scopes_disabled():
        submissions = (
            AllEventsSubmission.objects.filter(
                speakers__user=speaker.user,
                state__in=SubmissionStates.accepted_states,
                event__is_public=True,
            )
            .exclude(event=event)
            .order_by('-created')
            .select_related('event')
        )

        # Check if submissions is really contained in the latest published Schedule: There might be no
        # (public) schedule at all or it might be accepted but not scheduled (and therefore not publicly
        # visible)
        submissions_list = [s for s in submissions if s in s.event.talks]

    return submissions_list
