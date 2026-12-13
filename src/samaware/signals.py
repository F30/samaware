from django.dispatch import receiver
from django.template.loader import render_to_string
from django.urls import resolve, reverse
from django.utils.translation import gettext as _
from pretalx.common.signals import EventPluginSignal
from pretalx.orga.signals import html_above_orga_page, nav_event, submission_form

import samaware

from . import forms, queries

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

    if not request.user.has_perm(samaware.REQUIRED_PERMISSIONS, request.event):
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
                    'label': _('Tech Riders'),
                    'url': reverse('plugins:samaware:tech_rider_list', kwargs={'event': request.event.slug}),
                    'active': url.namespace == 'plugins:samaware' and url.url_name == 'tech_rider_list',
                },
                {
                    'label': _('Speaker Care Messages'),
                    'url': reverse(
                        'plugins:samaware:care_message_list', kwargs={'event': request.event.slug}
                    ),
                    'active': url.namespace == 'plugins:samaware' and url.url_name == 'care_message_list',
                },
            ],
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

    if not request.user.has_perm(samaware.REQUIRED_PERMISSIONS, request.event):
        return ''

    # Filter by the URL's code instead of loading the object first, so an unknown code yields no results
    # rather than an exception (which would break the whole page, since pretalx does not use send_robust())
    code = url.kwargs['code']
    is_speaker_page = url.url_name == SPEAKER_URL_NAME
    return _talk_overview_buttons_html(request, code, is_speaker_page) + _care_messages_html(
        request, code, is_speaker_page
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
    Returns Talk Overview buttons for the matching accepted Submissions, if any.
    """

    talks = queries.get_accepted_submissions(request.event)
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


@receiver(submission_form)
def submission_form_extensions(sender, request, instance, **kwargs):  # noqa: ARG001
    tech_rider_form = forms.SubmissionTechRiderForm(
        data=request.POST if request.method == 'POST' else None,
        submission=instance,
        author=request.user,
        prefix='samaware_tech_rider',
    )
    tech_rider_form.label = 'SamAware ' + _('Tech Rider')

    return [tech_rider_form]
