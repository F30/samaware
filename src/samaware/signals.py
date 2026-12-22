from django.dispatch import receiver
from django.template.loader import render_to_string
from django.urls import resolve, reverse
from django.utils.html import format_html
from django.utils.translation import gettext as _
from pretalx.common.signals import EventPluginSignal
from pretalx.orga.signals import (
    html_above_orga_page,
    html_below_orga_page,
    nav_event,
    nav_event_settings,
)

from . import queries
from .permissions import (
    ACCESS_PERMISSION,
    SENSITIVE_REQUIREMENT_PERMISSION,
    filter_visible_tech_requirements,
)

speaker_html = EventPluginSignal()
submission_html = EventPluginSignal()

# Orga pages showing SamAware information on the Speakers and Submissions they are about
SPEAKER_URL_NAME = 'speakers.view'
SUBMISSION_URL_NAMES = (
    'submissions.content.view',
    'submissions.speakers.view',
    'submissions.reviews',
    'submissions.comments.list',
    'submissions.history',
)


@receiver(nav_event, dispatch_uid='samaware_nav')
def navbar_info(sender, request, **kwargs):  # noqa: ARG001

    if not request.user.has_perm(ACCESS_PERMISSION, request.event):
        return []

    url = resolve(request.path_info)

    return [
        {
            'label': 'SamAware',
            'icon': 'samaware/samovar.svg',
            'url': reverse('plugins:samaware:dashboard', kwargs={'event': request.event.slug}),
            'active': url.namespace == 'plugins:samaware',
            'children': [
                {
                    'label': _('Dashboard'),
                    'url': reverse('plugins:samaware:dashboard', kwargs={'event': request.event.slug}),
                    'active': url.namespace == 'plugins:samaware' and url.url_name == 'dashboard',
                },
                {
                    'label': _('Talks missing speakers'),
                    'url': reverse(
                        'plugins:samaware:missing_speakers', kwargs={'event': request.event.slug}
                    ),
                    'active': url.namespace == 'plugins:samaware' and url.url_name == 'missing_speakers',
                },
                {
                    'label': _('Talks without recording'),
                    'url': reverse('plugins:samaware:no_recording', kwargs={'event': request.event.slug}),
                    'active': url.namespace == 'plugins:samaware' and url.url_name == 'no_recording',
                },
                {
                    'label': _('Tech Requirements'),
                    'url': reverse(
                        'plugins:samaware:tech_requirement_list', kwargs={'event': request.event.slug}
                    ),
                    'active': url.namespace == 'plugins:samaware'
                    and url.url_name.startswith('tech_requirement'),
                },
                {
                    'label': _('Speaker Care Messages'),
                    'url': reverse(
                        'plugins:samaware:care_message_list', kwargs={'event': request.event.slug}
                    ),
                    'active': url.namespace == 'plugins:samaware'
                    and url.url_name.startswith('care_message'),
                },
            ],
        }
    ]


@receiver(nav_event_settings, dispatch_uid='samaware_nav_settings')
def navbar_settings(sender, request, **kwargs):  # noqa: ARG001
    if not request.user.has_perm('orga.change_settings', request.event):
        return []

    url = resolve(request.path_info)

    return [
        {
            'label': 'SamAware',
            'url': reverse('plugins:samaware:settings', kwargs={'event': request.event.slug}),
            'active': url.namespace == 'plugins:samaware' and url.url_name == 'settings',
        }
    ]


@receiver(html_above_orga_page, dispatch_uid='samaware_above_orga_page')
def samaware_above_orga_page(sender, request, **kwargs):  # noqa: ARG001
    """
    Show Talk Overview buttons followed by Speaker Care Messages on pretalx's own pages.

    Only the Speaker detail page and the tabs of the Submission page are considered, so these features do not
    appear twice on SamAware's own pages and unrelated pages stay untouched.
    """

    url = request.resolver_match
    if not url or url.namespace != 'orga' or url.url_name not in (SPEAKER_URL_NAME, *SUBMISSION_URL_NAMES):
        return ''

    if not request.user.has_perm(ACCESS_PERMISSION, request.event):
        return ''

    # Filter by the URL's code instead of loading the object first, so an unknown code yields no results
    # rather than an exception (which would break the whole page, since pretalx does not use send_robust())
    code = url.kwargs['code']
    is_speaker_page = url.url_name == SPEAKER_URL_NAME
    return format_html(
        '{}{}',
        _talk_overview_buttons_html(request, code, is_speaker_page),
        _care_messages_html(request, code, is_speaker_page),
    )


@receiver(html_below_orga_page, dispatch_uid='samaware_below_orga_page')
def samaware_below_orga_page(sender, request, **kwargs):  # noqa: ARG001
    url = request.resolver_match
    if not url or url.namespace != 'orga' or url.url_name != 'submissions.content.view':
        return ''

    if not request.user.has_perm(ACCESS_PERMISSION, request.event):
        return ''

    submission_code = url.kwargs['code']
    requirements = request.event.tech_requirements.filter(
        submission__code__iexact=submission_code
    ).select_related('team')
    requirements = filter_visible_tech_requirements(requirements, request.event, request.user)
    can_add_requirement = (
        queries.get_accepted_submissions(request.event).filter(code__iexact=submission_code).exists()
    )
    return render_to_string(
        'samaware/fragments/submission_tech_requirements.html',
        {
            'tech_requirements': requirements,
            'submission_code': submission_code,
            'can_add_requirement': can_add_requirement,
        },
        request=request,
    )


def _care_messages_html(request, code, is_speaker_page):
    """
    Returns the matching Speaker Care Messages fragment, if any.
    """

    messages = request.event.speaker_care_messages.select_related('speaker', 'author')
    if is_speaker_page:
        messages = messages.filter(speaker__code__iexact=code)
    else:
        messages = messages.filter(speaker__submissions__code__iexact=code)

    if not messages:
        return ''

    return render_to_string(
        'samaware/fragments/care_messages.html', {'speaker_care_messages': messages}, request=request
    )


def _talk_overview_buttons_html(request, code, is_speaker_page):
    """
    Returns Talk Overview buttons for the matching relevant Submissions, if any.
    """

    talks = queries.get_relevant_submissions(
        request.event,
        include_sensitive=request.user.has_perm(SENSITIVE_REQUIREMENT_PERMISSION, request.event),
    )
    if is_speaker_page:
        talks = talks.filter(speakers__code__iexact=code).order_by('title')
    else:
        talks = talks.filter(code__iexact=code)

    talks = list(talks)
    if not talks:
        return ''

    return render_to_string(
        'samaware/fragments/talk_overview_buttons.html', {'talks': talks}, request=request
    )
