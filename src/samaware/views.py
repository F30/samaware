import datetime
from functools import cached_property

from csp.decorators import csp_update
from defusedcsv import csv
from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Max, Prefetch, Q
from django.http import HttpResponse, HttpResponseBadRequest, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.template.defaultfilters import linebreaks_filter
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.html import format_html
from django.utils.translation import gettext as _
from django.views.generic import DeleteView, DetailView, FormView, ListView, TemplateView, UpdateView, View
from django_context_decorator import context
from django_tables2 import SingleTableMixin
from pretalx.common.views.generic import CreateOrUpdateView
from pretalx.common.views.mixins import (
    ActionConfirmMixin,
    EventPermissionRequired,
    PermissionRequired,
)
from pretalx.person.models import SpeakerProfile
from pretalx.schedule.models import TalkSlot
from pretalx.submission.models.submission import Submission, SubmissionStates

from . import forms, models, queries, tables
from .permissions import (
    ACCESS_PERMISSION,
    SENSITIVE_REQUIREMENT_PERMISSION,
    filter_visible_tech_requirements,
)


# htmx requires 'unsafe-eval' for its "delay" Modifier
# We could probably do cool stuff with nonces (`htmx.config.inlineScriptNonce`), but that would require
# nonces to be globally enabled for script-src from the pretalx config
# Given that this is only 'unsafe-eval' (*not* 'unsafe-inline'), I can live with it for now
@method_decorator(csp_update({'script-src': ["'unsafe-eval'"]}), name='dispatch')
class Dashboard(EventPermissionRequired, TemplateView):
    permission_required = ACCESS_PERMISSION
    template_name = 'samaware/dashboard.html'
    timeframe = datetime.timedelta(hours=4)

    def get_context_data(self, **kwargs):
        data = super().get_context_data(**kwargs)

        no_recording_slots = queries.get_slots_without_recording(self.request.event)

        data['total_speakers'] = queries.get_all_speakers(self.request.event)
        data['arrived_speakers'] = queries.get_arrived_speakers(self.request.event)
        data['slots_missing_speakers'] = queries.get_slots_missing_speakers(
            self.request.event, self.timeframe
        )
        data['unreleased_changes'] = self.request.event.wip_schedule.changes
        data['speaker_care_messages'] = self.request.event.speaker_care_messages.all()
        tech_requirements = models.TechRequirement.with_slots.filter(event=self.request.event)
        tech_requirements = filter_visible_tech_requirements(
            tech_requirements, self.request.event, self.request.user
        )
        data['tech_requirements'] = tech_requirements.active()
        data['tech_requirements_4h'] = tech_requirements.active(self.timeframe)
        data['tech_requirements_needs_info'] = data['tech_requirements'].filter(
            status=models.TechRequirement.Status.NEEDS_INFO
        )
        data['no_recording_slots'] = no_recording_slots
        data['no_recording_no_requirement_slots'] = no_recording_slots.exclude(
            submission__in=queries.get_submissions_with_tech_requirements(
                self.request.event,
                include_sensitive=self.request.user.has_perm(
                    SENSITIVE_REQUIREMENT_PERMISSION, self.request.event
                ),
            )
        )
        data['no_recording_slots_4h'] = queries.get_slots_without_recording(
            self.request.event, self.timeframe
        )

        return data


class TalkOverview(PermissionRequired, DetailView):
    permission_required = ACCESS_PERMISSION
    slug_field = 'code'
    slug_url_kwarg = 'code'
    template_name = 'samaware/talk_overview.html'
    context_object_name = 'submission'

    def get_queryset(self):
        return queries.get_relevant_submissions(
            self.request.event,
            include_sensitive=self.request.user.has_perm(
                SENSITIVE_REQUIREMENT_PERMISSION, self.request.event
            ),
        ).select_related('event', 'track')

    def get_context_data(self, **kwargs):
        data = super().get_context_data(**kwargs)
        obj = self.object

        data['submission_is_confirmed'] = obj.state == SubmissionStates.CONFIRMED
        data['submission_unreleased_changes'] = queries.get_unreleased_changes_for_submission(obj)
        # Get Submission's slots in the currrent WiP Schedule
        data['submission_wip_slots'] = obj.slots.filter(schedule__version__isnull=True)

        data['other_event_talks'] = {
            speaker: queries.get_talks_in_other_events(speaker, obj.event) for speaker in obj.speakers.all()
        }
        data['speaker_care_messages'] = self.request.event.speaker_care_messages.filter(
            speaker__in=obj.speakers.all()
        )

        # Includes every status, in the model's default order
        data['tech_requirements'] = filter_visible_tech_requirements(
            obj.tech_requirements.select_related('team'), self.request.event, self.request.user
        )
        data['can_add_requirement'] = queries.get_accepted_submissions(obj.event).filter(pk=obj.pk).exists()

        return data


class SpeakerToggleArrived(PermissionRequired, View):
    """
    Toggle a Speaker's arrival status for a relevant Submission.

    pretalx's endpoint requires permissions that SamAware-only users may not have and restricts arrival
    marking to a time window, so SamAware provides its own endpoint.
    """

    permission_required = ACCESS_PERMISSION
    http_method_names = ['post']

    def get_object(self):
        speakers = SpeakerProfile.objects.filter(
            event=self.request.event,
            submissions__in=queries.get_relevant_submissions(
                self.request.event,
                include_sensitive=self.request.user.has_perm(
                    SENSITIVE_REQUIREMENT_PERMISSION, self.request.event
                ),
            ),
        ).select_related('event')
        return get_object_or_404(speakers.distinct(), code__iexact=self.kwargs['code'])

    def get_permission_object(self):
        return self.object

    @transaction.atomic
    def post(self, request, *_args, **_kwargs):
        speaker = SpeakerProfile.objects.select_for_update().get(pk=self.object.pk)
        speaker.has_arrived = not speaker.has_arrived
        speaker.save(update_fields=['has_arrived'])

        action = 'pretalx.speaker.arrived' if speaker.has_arrived else 'pretalx.speaker.unarrived'
        speaker.user.log_action(action, data={'event': request.event.slug}, person=request.user, orga=True)

        return HttpResponse(status=204)


class MissingSpeakersList(EventPermissionRequired, SingleTableMixin, ListView):
    permission_required = ACCESS_PERMISSION
    table_class = tables.MissingSpeakersTable
    table_pagination = False
    table_template_name = settings.DJANGO_TABLES2_TEMPLATE
    template_name = 'samaware/missing_speakers_list.html'
    context_object_name = 'slots'
    upcoming_timeframe = datetime.timedelta(hours=4)

    def get_queryset(self):
        filter_form = self.filter_form()
        if filter_form.is_valid() and filter_form.cleaned_data.get('upcoming'):
            slots = queries.get_slots_missing_speakers(self.request.event, timeframe=self.upcoming_timeframe)
        else:
            slots = queries.get_slots_missing_speakers(self.request.event)

        return slots.select_related(
            'submission', 'submission__track', 'submission__event', 'room'
        ).prefetch_related('submission__speakers')

    @context
    def filter_form(self):
        return forms.UpcomingFilter(self.request.GET)


class NoRecordingList(EventPermissionRequired, SingleTableMixin, ListView):
    permission_required = ACCESS_PERMISSION
    table_class = tables.NoRecordingTable
    table_pagination = False
    table_template_name = settings.DJANGO_TABLES2_TEMPLATE
    template_name = 'samaware/no_recording_list.html'
    context_object_name = 'slots'
    upcoming_timeframe = datetime.timedelta(hours=4)

    def get_queryset(self):
        filter_form = self.filter_form()

        if filter_form.is_valid() and filter_form.cleaned_data.get('upcoming'):
            slots = queries.get_slots_without_recording(
                self.request.event, timeframe=self.upcoming_timeframe
            )
        else:
            slots = queries.get_slots_without_recording(self.request.event)

        if filter_form.is_valid() and filter_form.cleaned_data.get('no_requirement'):
            slots = slots.exclude(
                submission__in=queries.get_submissions_with_tech_requirements(
                    self.request.event,
                    include_sensitive=self.request.user.has_perm(
                        SENSITIVE_REQUIREMENT_PERMISSION, self.request.event
                    ),
                )
            )

        return slots.select_related('submission', 'submission__track', 'submission__event', 'room')

    @context
    def filter_form(self):
        return forms.NoRecordingFilter(self.request.GET)


class TechRequirementList(EventPermissionRequired, SingleTableMixin, ListView):
    permission_required = ACCESS_PERMISSION
    table_class = tables.TechRequirementTable
    table_pagination = False
    table_template_name = settings.DJANGO_TABLES2_TEMPLATE
    template_name = 'samaware/tech_requirement_list.html'
    context_object_name = 'requirements'

    def get_queryset(self):
        # The title link uses the Requirement's Event; the talk link uses the Submission's Event
        queryset = models.TechRequirement.with_slots.filter(event=self.request.event).select_related(
            'event', 'submission__event', 'team'
        )
        queryset = filter_visible_tech_requirements(queryset, self.request.event, self.request.user)
        if not self.filter_form.is_valid():
            return queryset.none()

        queryset = self.filter_form.filter_queryset(queryset)
        if not self.filter_form.cleaned_data.get('status'):
            queryset = queryset.exclude(status=models.TechRequirement.Status.WONT_DO)
        return queryset

    def get_table_kwargs(self):
        kwargs = super().get_table_kwargs()
        kwargs['rooms'] = {room.pk: str(room) for room in self.request.event.rooms.all()}
        return kwargs

    @context
    @cached_property
    def filter_form(self):
        return forms.TechRequirementFilter.from_query(
            self.request.GET, self.request.event, self.request.user
        )


class TechRequirementDetail(PermissionRequired, DetailView):
    permission_required = ACCESS_PERMISSION
    model = models.TechRequirement
    template_name = 'samaware/tech_requirement_detail.html'
    context_object_name = 'requirement'

    def get_queryset(self):
        queryset = models.TechRequirement.objects.filter(event=self.request.event).select_related(
            'submission__event', 'team', 'author'
        )
        return filter_visible_tech_requirements(queryset, self.request.event, self.request.user)

    def get_permission_object(self):
        return self.get_object().submission

    def get_context_data(self, **kwargs):
        data = super().get_context_data(**kwargs)

        data['comments'] = self.object.comments.select_related('author')
        data['comment_form'] = forms.TechRequirementCommentForm()
        data['slot'] = (
            self.object.submission.slots.filter(schedule__version__isnull=True, start__isnull=False)
            .select_related('room')
            .order_by('start', 'pk')
            .first()
        )
        data['can_moderate_comments'] = self.request.user.has_perm(
            'orga.change_settings', self.request.event
        )

        return data


class TechRequirementEdit(PermissionRequired, CreateOrUpdateView):
    permission_required = ACCESS_PERMISSION
    model = models.TechRequirement
    form_class = forms.TechRequirementForm
    template_name = 'samaware/tech_requirement_edit.html'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.object = None

    def get_object(self, _queryset=None):
        if self.object is not None:
            return self.object
        if 'pk' in self.kwargs:
            queryset = models.TechRequirement.objects.filter(event=self.request.event).select_related(
                'submission__event', 'author'
            )
            queryset = filter_visible_tech_requirements(queryset, self.request.event, self.request.user)
            return get_object_or_404(queryset, pk=self.kwargs['pk'])
        return None

    def get_permission_object(self):
        obj = self.get_object()
        if obj:
            return obj.submission
        else:
            return self.request.event

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()

        submission_queryset = queries.get_accepted_submissions(self.request.event)
        if self.object:
            submission_queryset |= self.request.event.submissions.filter(pk=self.object.submission.pk)
        kwargs['submission_queryset'] = submission_queryset
        kwargs['team_queryset'] = queries.get_requirement_teams(self.request.event)
        kwargs['allow_sensitive'] = self.request.user.has_perm(
            SENSITIVE_REQUIREMENT_PERMISSION, self.request.event
        )

        if not self.object and 'submission' in self.request.GET:
            submission = submission_queryset.filter(code__iexact=self.request.GET['submission']).first()
            if submission:
                kwargs['submission_initial'] = submission

        return kwargs

    def get_context_data(self, **kwargs):
        data = super().get_context_data(**kwargs)
        data['late_change_warning'] = self.object.get_late_change_warning() if self.object else None
        data['has_requirement_teams'] = data['form'].fields['team'].queryset.exists()
        if not data['has_requirement_teams']:
            data['can_configure_teams'] = self.request.user.has_perm(
                'orga.change_settings', self.request.event
            )
        return data

    def form_valid(self, form, _skip_logging=False):
        previous_status = None
        if self.object:
            previous_status = self.object.apply_edit_status(form.changed_data)

        self.object = form.save(commit=False)
        self.object.event = self.request.event
        if not self.object.pk:
            self.object.author = self.request.user

        self.object.save()

        if previous_status is not None:
            if 'team' in form.changed_data:
                message = _(
                    'The status was automatically changed from {old} to {new} because the team was changed.'
                )
            else:
                message = _(
                    'The status was automatically changed from {old} to {new} because the title or text '
                    'was changed.'
                )
            status_enum = models.TechRequirement.Status
            # Single `<span>`, as pretalx renders messages in flex containers that split up inline markup
            messages.info(
                self.request,
                format_html(
                    '<span>{}</span>',
                    format_html(
                        message,
                        old=format_html('<em>{}</em>', status_enum(previous_status).label),
                        new=format_html('<em>{}</em>', status_enum(self.object.status).label),
                    ),
                ),
            )

        if self.object.status in self.object.LATE_CHANGE_STATUSES and (
            warning := self.object.get_late_change_warning()
        ):
            messages.warning(self.request, warning)

        return HttpResponseRedirect(self.get_success_url())

    def get_success_url(self):
        return reverse(
            'plugins:samaware:tech_requirement_detail',
            kwargs={'event': self.request.event.slug, 'pk': self.object.pk},
        )


class TechRequirementDelete(PermissionRequired, ActionConfirmMixin, DeleteView):
    permission_required = ACCESS_PERMISSION
    model = models.TechRequirement

    def get_queryset(self):
        queryset = models.TechRequirement.objects.filter(event=self.request.event).select_related(
            'submission__event'
        )
        return filter_visible_tech_requirements(queryset, self.request.event, self.request.user)

    def get_permission_object(self):
        return self.get_object().submission

    @property
    def action_object_name(self):
        return _('Tech Requirement') + ': ' + self.get_object().title

    @property
    def action_back_url(self):
        return self.get_object().get_absolute_url()

    @property
    def success_url(self):
        return reverse('plugins:samaware:tech_requirement_list', kwargs={'event': self.request.event.slug})

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        if warning := self.object.get_late_change_warning():
            messages.warning(request, warning)
        return super().get(request, *args, **kwargs)

    def form_valid(self, form):
        warning = self.object.get_late_change_warning()
        response = super().form_valid(form)
        if warning:
            messages.warning(self.request, warning)
        return response


class TechRequirementStatusChange(PermissionRequired, View):
    permission_required = ACCESS_PERMISSION
    http_method_names = ['post']

    def get_object(self):
        # The redirect uses the Requirement's Event; pretalx checks permissions on the Submission's Event
        queryset = models.TechRequirement.objects.filter(event=self.request.event).select_related(
            'event', 'submission__event'
        )
        queryset = filter_visible_tech_requirements(queryset, self.request.event, self.request.user)
        return get_object_or_404(queryset, pk=self.kwargs['pk'])

    def get_permission_object(self):
        return self.get_object().submission

    def post(self, request, *_args, **_kwargs):
        requirement = self.get_object()
        form = forms.TechRequirementStatusForm(request.POST)
        if not form.is_valid():
            return HttpResponseBadRequest(_('Invalid status'))

        requirement.status = form.cleaned_data['status']
        requirement.save(update_fields=['status', 'updated'])

        if requirement.status in requirement.LATE_CHANGE_STATUSES and (
            warning := requirement.get_late_change_warning()
        ):
            messages.warning(request, warning)

        return HttpResponseRedirect(requirement.get_absolute_url())


class TechRequirementCommentCreate(PermissionRequired, View):
    permission_required = ACCESS_PERMISSION
    http_method_names = ['post']

    def get_object(self):
        # The redirect uses the Requirement's Event; pretalx checks permissions on the Submission's Event
        queryset = models.TechRequirement.objects.filter(event=self.request.event).select_related(
            'event', 'submission__event'
        )
        queryset = filter_visible_tech_requirements(queryset, self.request.event, self.request.user)
        return get_object_or_404(queryset, pk=self.kwargs['pk'])

    def get_permission_object(self):
        return self.get_object().submission

    def post(self, request, *_args, **_kwargs):
        requirement = self.get_object()
        form = forms.TechRequirementCommentForm(request.POST)

        if form.is_valid():
            comment = form.save(commit=False)
            comment.requirement = requirement
            comment.author = request.user
            comment.save()

            if warning := requirement.get_late_change_warning():
                messages.warning(request, warning)

            return HttpResponseRedirect(requirement.get_absolute_url() + f'#comment-{comment.pk}')

        messages.error(request, _('The comment could not be saved. Please enter a text.'))
        return HttpResponseRedirect(requirement.get_absolute_url())


class TechRequirementCommentDelete(PermissionRequired, ActionConfirmMixin, DeleteView):
    permission_required = ACCESS_PERMISSION
    model = models.TechRequirementComment

    def get_queryset(self):
        comments = models.TechRequirementComment.objects.filter(requirement__event=self.request.event)
        if not self.request.user.has_perm(SENSITIVE_REQUIREMENT_PERMISSION, self.request.event):
            comments = comments.exclude(requirement__sensitive=True)
        # The back link and moderation check use the Requirement's Event; pretalx uses the Submission's
        return comments.select_related('author', 'requirement__event', 'requirement__submission__event')

    def get_permission_object(self):
        return self.get_object().requirement.submission

    def has_permission(self):
        return super().has_permission() and self.get_object().can_be_deleted_by(self.request.user)

    @property
    def action_object_name(self):
        comment = self.get_object()
        author = comment.author.get_display_name() if comment.author else _('Unknown author')
        return _('Comment by {author} on Tech Requirement "{title}"').format(
            author=author, title=comment.requirement.title
        )

    @property
    def action_back_url(self):
        return self.get_object().requirement.get_absolute_url()

    def get_success_url(self):
        return reverse(
            'plugins:samaware:tech_requirement_detail',
            kwargs={'event': self.request.event.slug, 'pk': self.object.requirement_id},
        )


class TechRequirementExportPage(EventPermissionRequired, TemplateView):
    permission_required = ACCESS_PERMISSION
    template_name = 'samaware/tech_requirement_export.html'

    def get_context_data(self, **kwargs):
        data = super().get_context_data(**kwargs)
        query = self.request.GET
        filter_form = forms.TechRequirementExportFilter.from_query(
            query, self.request.event, self.request.user
        )
        data['filter_form'] = filter_form

        if filter_form.is_valid():
            download_url = reverse(
                'plugins:samaware:tech_requirement_export_csv',
                kwargs={'event': self.request.event.slug},
            )
            if query:
                download_url += '?' + query.urlencode()
            data['download_url'] = download_url

        return data


class TechRequirementExport(EventPermissionRequired, View):
    permission_required = ACCESS_PERMISSION
    http_method_names = ['get']

    @staticmethod
    def _format_csv_datetime(value):
        if value is None:
            return ''
        return timezone.localtime(value).strftime('%Y-%m-%d %H:%M')

    def get(self, request, *_args, **_kwargs):
        filter_form = forms.TechRequirementExportFilter.from_query(request.GET, request.event, request.user)
        if not filter_form.is_valid():
            return HttpResponseBadRequest()

        queryset = models.TechRequirement.with_slots.filter(event=request.event).select_related(
            'event', 'submission', 'team', 'author'
        )
        queryset = filter_visible_tech_requirements(queryset, request.event, request.user)
        queryset = filter_form.filter_queryset(queryset)
        if not filter_form.cleaned_data.get('include_sensitive'):
            queryset = queryset.exclude(sensitive=True)
        queryset = queryset.annotate(
            comment_count=Count('comments'), latest_comment=Max('comments__created')
        )
        rooms = {room.pk: str(room) for room in request.event.rooms.all()}

        timestamp = timezone.localtime().strftime('%Y-%m-%d-%H%M')
        response = HttpResponse(content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = (
            f'attachment; filename="{request.event.slug}-tech-requirements-{timestamp}.csv"'
        )
        # Byte order mark, so spreadsheet applications detect UTF-8
        response.write('\ufeff')

        writer = csv.writer(response)
        writer.writerow(
            [
                _('Talk code'),
                _('Talk title'),
                _('Start'),
                _('Room'),
                _('Title'),
                _('Team'),
                _('Status'),
                _('Text'),
                _('Updated'),
                _('Comments'),
                _('Latest comment'),
                # Keep the column stable for downstream scripts and spreadsheets
                _('Sensitive'),
                _('Author'),
                _('URL'),
            ]
        )
        for requirement in queryset:
            writer.writerow(
                [
                    requirement.submission.code,
                    requirement.submission.title,
                    self._format_csv_datetime(requirement.slot_start),
                    rooms.get(requirement.slot_room_id, ''),
                    requirement.title,
                    requirement.team.name if requirement.team else '',
                    requirement.get_status_display(),
                    requirement.text,
                    self._format_csv_datetime(requirement.updated),
                    requirement.comment_count,
                    self._format_csv_datetime(requirement.latest_comment),
                    _('yes') if requirement.sensitive else _('no'),
                    requirement.author.get_display_name() if requirement.author else '',
                    request.build_absolute_uri(requirement.get_absolute_url()),
                ]
            )
        return response


class CareMessageList(EventPermissionRequired, SingleTableMixin, ListView):
    permission_required = ACCESS_PERMISSION
    table_class = tables.CareMessageTable
    table_pagination = False
    table_template_name = settings.DJANGO_TABLES2_TEMPLATE
    template_name = 'samaware/care_message_list.html'
    # "messages" is already used globally
    context_object_name = 'care_messages'

    def get_queryset(self):
        messages = models.SpeakerCareMessage.objects.filter(event=self.request.event)
        # Do *not* call `sort_queryset()` here in order to already have a queryset (`self.object_list`)
        # available during sorting itself, which is required to sort by "first_talk_start"
        return messages.select_related('speaker')

    def get_table_kwargs(self):
        kwargs = super().get_table_kwargs()
        kwargs['speaker_talks'] = queries.talks_for_speakers(self.speakers_with_message, self.request.event)
        kwargs['speaker_first_slots'] = queries.first_slot_for_speakers(
            self.speakers_with_message, self.request.event
        )
        return kwargs

    @cached_property
    def speakers_with_message(self):
        return [msg.speaker for msg in self.object_list]


class CareMessageEdit(PermissionRequired, CreateOrUpdateView):
    permission_required = ACCESS_PERMISSION
    model = models.SpeakerCareMessage
    form_class = forms.CareMessageForm
    template_name = 'samaware/care_message_edit.html'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.object = None

    def get_object(self, _queryset=None):
        if self.object is not None:
            return self.object
        elif 'pk' in self.kwargs:
            return models.SpeakerCareMessage.objects.get(pk=self.kwargs['pk'], event=self.request.event)
        else:
            return None

    def get_permission_object(self):
        obj = self.get_object()
        if obj:
            return obj.speaker
        else:
            return self.request.event

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()

        speaker_queryset = self.request.event.speakers
        kwargs['speaker_queryset'] = speaker_queryset.order_by('name')

        if not self.get_object() and 'speaker' in self.request.GET:
            speaker = speaker_queryset.filter(code=self.request.GET['speaker']).first()
            if speaker:
                kwargs['speaker_initial'] = speaker

        return kwargs

    def form_valid(self, form, _skip_logging=False):
        self.object = form.save(commit=False)
        self.object.event = self.request.event
        self.object.author = self.request.user

        self.object.save()

        return HttpResponseRedirect(self.get_success_url())

    @context
    def speaker_profile(self):
        if self.object is None:
            return None
        return self.object.speaker


class CareMessageDelete(PermissionRequired, ActionConfirmMixin, DeleteView):
    permission_required = ACCESS_PERMISSION
    model = models.SpeakerCareMessage

    def get_permission_object(self):
        return self.get_object().speaker

    @property
    def action_object_name(self):
        return _('Speaker Care Message regarding:') + ' ' + self.get_object().speaker.get_display_name()

    @property
    def action_back_url(self):
        return self.get_object().get_absolute_url()

    @property
    def success_url(self):
        return reverse('plugins:samaware:care_message_list', kwargs={'event': self.get_object().event.slug})


class SamAwareSettingsView(EventPermissionRequired, FormView):
    permission_required = 'orga.change_settings'
    form_class = forms.SamAwareSettingsForm
    template_name = 'samaware/settings.html'

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['event'] = self.request.event
        return kwargs

    def form_valid(self, form):
        form.save()
        return super().form_valid(form)

    def get_success_url(self):
        return self.request.path


class SearchFragment(EventPermissionRequired, TemplateView):
    """
    Searches all relevant Submissions by title and speaker name, showing only their WIP slots.
    """

    permission_required = ACCESS_PERMISSION
    template_name = 'samaware/fragments/search_result.html'

    def get_context_data(self, **kwargs):
        data = super().get_context_data(**kwargs)

        submissions = queries.get_relevant_submissions(
            self.request.event,
            include_sensitive=self.request.user.has_perm(
                SENSITIVE_REQUIREMENT_PERMISSION, self.request.event
            ),
        )
        query = self.request.GET.get('query')
        if query:
            submissions = submissions.filter(
                Q(title__icontains=query)
                | Q(speakers__name__icontains=query)
                | Q(speakers__user__name__icontains=query)
            )

        wip_slots = (
            TalkSlot.objects.filter(schedule=self.request.event.wip_schedule, start__isnull=False)
            .select_related('room')
            .order_by('start', 'pk')
        )
        data['submissions'] = (
            submissions.order_by('title')
            .distinct()
            .select_related('track', 'event')
            .prefetch_related('speakers', Prefetch('slots', queryset=wip_slots, to_attr='wip_slots'))
        )

        return data


class InternalNotesFragment(PermissionRequired, UpdateView):
    permission_required = ACCESS_PERMISSION
    model = Submission
    slug_field = 'code'
    slug_url_kwarg = 'code'
    form_class = forms.InternalNotesForm
    template_name = 'samaware/fragments/form_or_content.html'

    def get_queryset(self):
        return queries.get_relevant_submissions(
            self.request.event,
            include_sensitive=self.request.user.has_perm(
                SENSITIVE_REQUIREMENT_PERMISSION, self.request.event
            ),
        )

    def get_context_data(self, **kwargs):
        data = super().get_context_data(**kwargs)

        data['headline'] = _('Internal Notes')
        data['show_form'] = True
        data['fragment_target'] = self.request.path

        return data

    def form_valid(self, form):
        self.object = form.save()

        data = self.get_context_data()
        data['show_form'] = False
        data['content'] = linebreaks_filter(self.object.internal_notes)

        return self.render_to_response(data)
