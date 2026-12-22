from datetime import timedelta

from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django_scopes.forms import SafeModelChoiceField, SafeModelMultipleChoiceField
from pretalx.common.forms.renderers import InlineFormRenderer
from pretalx.common.forms.widgets import EnhancedSelect
from pretalx.event.models import Team
from pretalx.schedule.models import Room
from pretalx.submission.models import Submission

from . import queries
from .models import SamAwareSettings, SpeakerCareMessage, TechRequirement, TechRequirementComment
from .permissions import SENSITIVE_REQUIREMENT_PERMISSION


class SubmissionChoiceField(SafeModelChoiceField):
    def label_from_instance(self, obj):
        return obj.title


class SpeakerChoiceField(SafeModelChoiceField):
    def label_from_instance(self, obj):
        return obj.get_display_name()


class TeamChoiceField(SafeModelChoiceField):
    def label_from_instance(self, obj):
        return obj.name


class LabelFirstCheckboxSelectMultiple(forms.CheckboxSelectMultiple):
    """
    Renders each option's label before its checkbox, like the single checkboxes in the filter forms.
    """

    option_template_name = 'samaware/widgets/label_first_option.html'


class UpcomingFilter(forms.Form):
    # Restore Django's default renderer, which gets overwritten globally by pretalx
    default_renderer = forms.renderers.DjangoTemplates

    upcoming = forms.BooleanField(label=_('Next 4 hours only'), label_suffix='', required=False)


class NoRecordingFilter(UpcomingFilter):
    no_requirement = forms.BooleanField(
        label=_('Without Tech Requirement only'), label_suffix='', required=False
    )


class BaseTechRequirementFilter(UpcomingFilter):
    """
    Shared filters for the Tech Requirement list and export.
    """

    upcoming_timeframe = timedelta(hours=4)
    DEFAULTS = {'own_teams': 'on'}

    # Marker to tell a first visit (no query string) apart from unchecked options, which send nothing
    filtered = forms.CharField(widget=forms.HiddenInput, initial='1', required=False)

    only_future = forms.BooleanField(
        label=_('Only future talks'),
        label_suffix='',
        required=False,
        widget=forms.CheckboxInput(attrs={'title': _('Includes unscheduled talks')}),
    )
    own_teams = forms.BooleanField(label=_('Only my teams'), label_suffix='', required=False)
    team = TeamChoiceField(
        queryset=Team.objects.none(), label=_('Team'), empty_label=_('All teams'), required=False
    )
    room = SafeModelChoiceField(
        queryset=Room.objects.none(), label=_('Room'), empty_label=_('All rooms'), required=False
    )
    status = forms.MultipleChoiceField(
        label=_('Status'),
        choices=TechRequirement.Status.choices,
        widget=LabelFirstCheckboxSelectMultiple,
        required=False,
    )

    def __init__(self, *args, **kwargs):
        self.event = kwargs.pop('event')
        self.user = kwargs.pop('user')
        super().__init__(*args, **kwargs)

        # The safe fields start out empty, so their querysets are set afterwards
        self.fields['team'].queryset = queries.get_requirement_teams(self.event)
        self.fields['room'].queryset = self.event.rooms.all()

        if not queries.get_requirement_teams(self.event).filter(members=self.user).exists():
            del self.fields['own_teams']

    @classmethod
    def from_query(cls, query_dict, event, user):
        """
        Binds the form to a query string.

        Without the "filtered" marker (first visit or a link without filters), the default options are
        added to the data. The marker is added as well, so unchecking a default option sticks.
        """

        data = query_dict.copy()
        if 'filtered' not in data:
            data['filtered'] = '1'
            for key, value in cls.DEFAULTS.items():
                data.setdefault(key, value)

        return cls(data, event=event, user=user)

    def filter_queryset(self, queryset):
        """
        Applies the cleaned filters to a queryset of Tech Requirements.

        Requires a valid form. Applies no status default, so without a status filter all statuses are kept.

        Args:
            queryset: Tech Requirements to filter, usually scoped to the Event already.

        Returns:
            The filtered queryset.
        """

        filters = self.cleaned_data
        now = timezone.now()

        if filters.get('upcoming'):
            queryset = queryset.filter(slot_start__gt=now, slot_start__lt=now + self.upcoming_timeframe)
        if filters.get('only_future'):
            queryset = queryset.future()

        if filters.get('team'):
            queryset = queryset.filter(team=filters['team'])
        elif filters.get('own_teams'):
            own_teams = queries.get_requirement_teams(self.event).filter(members=self.user)
            queryset = queryset.filter(team__in=own_teams)

        if filters.get('room'):
            queryset = queryset.filter(slot_room_id=filters['room'].pk)

        if filters.get('status'):
            queryset = queryset.filter(status__in=filters['status'])

        return queryset


class TechRequirementFilter(BaseTechRequirementFilter):
    """
    Filters for TechRequirementList.
    """

    DEFAULTS = {**BaseTechRequirementFilter.DEFAULTS, 'only_future': 'on'}


class TechRequirementExportFilter(BaseTechRequirementFilter):
    """
    Filters for TechRequirementExport.
    """

    include_sensitive = forms.BooleanField(
        label=_('Include sensitive Requirements'), label_suffix='', required=False
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.user.has_perm(SENSITIVE_REQUIREMENT_PERMISSION, self.event):
            del self.fields['include_sensitive']


class InternalNotesForm(forms.ModelForm):
    default_renderer = forms.renderers.DjangoTemplates

    class Meta:
        model = Submission
        fields = ['internal_notes']


class TechRequirementForm(forms.ModelForm):
    class Meta:
        model = TechRequirement
        fields = ['submission', 'team', 'title', 'text', 'sensitive']
        field_classes = {
            'submission': SubmissionChoiceField,
            'team': TeamChoiceField,
        }
        widgets = {'submission': EnhancedSelect()}
        help_texts = {
            'team': _('Assignment sets who is responsible, not who can access the requirement.'),
        }

    def __init__(self, *args, **kwargs):
        submission_queryset = kwargs.pop('submission_queryset')
        submission_initial = kwargs.pop('submission_initial', None)
        team_queryset = kwargs.pop('team_queryset')
        allow_sensitive = kwargs.pop('allow_sensitive', False)

        super().__init__(*args, **kwargs)

        if not allow_sensitive:
            del self.fields['sensitive']
        self.fields['submission'].queryset = submission_queryset
        if submission_initial:
            self.fields['submission'].initial = submission_initial
        self.fields['team'].queryset = team_queryset
        self.fields['team'].required = True


class TechRequirementStatusForm(forms.Form):
    status = forms.ChoiceField(choices=TechRequirement.Status.choices)


class TechRequirementCommentForm(forms.ModelForm):
    default_renderer = InlineFormRenderer

    class Meta:
        model = TechRequirementComment
        fields = ['text']


class CareMessageForm(forms.ModelForm):
    class Meta:
        model = SpeakerCareMessage
        fields = ['speaker', 'text']
        field_classes = {
            'speaker': SpeakerChoiceField,
        }
        widgets = {'speaker': EnhancedSelect()}

    def __init__(self, *args, **kwargs):
        speaker_queryset = kwargs.pop('speaker_queryset')
        speaker_initial = kwargs.pop('speaker_initial', None)

        super().__init__(*args, **kwargs)

        self.fields['speaker'].queryset = speaker_queryset
        if speaker_initial:
            self.fields['speaker'].initial = speaker_initial


class SamAwareSettingsForm(forms.ModelForm):
    class Meta:
        model = SamAwareSettings
        fields = ['access_teams', 'sensitive_requirement_teams', 'requirement_teams']
        field_classes = {
            'access_teams': SafeModelMultipleChoiceField,
            'sensitive_requirement_teams': SafeModelMultipleChoiceField,
            'requirement_teams': SafeModelMultipleChoiceField,
        }
        widgets = {
            'access_teams': forms.CheckboxSelectMultiple,
            'sensitive_requirement_teams': forms.CheckboxSelectMultiple,
            'requirement_teams': forms.CheckboxSelectMultiple,
        }
        labels = {
            'access_teams': _('Teams with access to SamAware'),
            'sensitive_requirement_teams': _('Teams with access to sensitive Tech Requirements'),
            'requirement_teams': _('Teams that can be assigned to Tech Requirements'),
        }
        help_texts = {
            'access_teams': _(
                'Members do not need any other permission for SamAware, but pretalx itself requires at '
                'least one permission per team.'
            ),
            'sensitive_requirement_teams': _(
                'Teams with "Can work with and change proposals" always have access to sensitive Tech '
                'Requirements. Selected teams must also be selected for access to SamAware.'
            ),
        }

    def __init__(self, *args, **kwargs):
        event = kwargs.pop('event')
        self.instance = SamAwareSettings.for_event(event)
        super().__init__(*args, **kwargs, instance=self.instance)
        teams = queries.get_event_teams(event)
        for field in ('access_teams', 'sensitive_requirement_teams', 'requirement_teams'):
            self.fields[field].queryset = teams.select_related('organiser')

    def clean(self):
        cleaned_data = super().clean()
        access_teams = set(cleaned_data.get('access_teams') or ())
        sensitive_teams = cleaned_data.get('sensitive_requirement_teams') or ()
        without_access = [team for team in sensitive_teams if team not in access_teams]
        if without_access:
            names = ', '.join(team.name for team in without_access)
            self.add_error(
                'sensitive_requirement_teams',
                _('Selected teams must also be selected for access to SamAware: {teams}.').format(
                    teams=names
                ),
            )
        return cleaned_data
