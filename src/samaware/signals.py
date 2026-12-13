from django.dispatch import receiver
from django.template.loader import render_to_string
from django.urls import resolve, reverse
from django.utils.translation import gettext as _
from pretalx.common.signals import EventPluginSignal
from pretalx.orga.signals import html_above_orga_page, nav_event, submission_form

import samaware

from . import forms

speaker_html = EventPluginSignal()
submission_html = EventPluginSignal()

# Orga pages showing the Speaker Care Messages of the Speakers they are about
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


@receiver(html_above_orga_page, dispatch_uid='samaware_care_messages')
def care_messages_above_orga_page(sender, request, **kwargs):  # noqa: ARG001
    """
    Show Speaker Care Messages on pretalx's own Speaker and Submission pages.

    Only the Speaker detail page and the tabs of the Submission page are considered, so the messages do not
    appear twice on SamAware's own pages and unrelated pages stay untouched.
    """

    url = request.resolver_match
    if not url or url.namespace != 'orga' or url.url_name not in (SPEAKER_URL_NAME, *SUBMISSION_URL_NAMES):
        return ''

    if not request.user.has_perm(samaware.REQUIRED_PERMISSIONS, request.event):
        return ''

    messages = request.event.speaker_care_messages.select_related('speaker', 'author')

    # Filter by the URL's code instead of loading the object first, so an unknown code yields no messages
    # rather than an exception (which would break the whole page, since pretalx does not use send_robust())
    code = url.kwargs['code']
    if url.url_name == SPEAKER_URL_NAME:
        messages = messages.filter(speaker__code__iexact=code)
    else:
        messages = messages.filter(speaker__submissions__code__iexact=code)

    if not messages:
        return ''

    return render_to_string(
        'samaware/fragments/care_messages.html', {'speaker_care_messages': messages}, request=request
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
