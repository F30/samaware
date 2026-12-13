from django.dispatch import receiver
from django.urls import resolve, reverse
from django.utils.translation import gettext as _
from pretalx.common.signals import EventPluginSignal
from pretalx.orga.signals import nav_event, submission_form

import samaware

from . import forms

speaker_html = EventPluginSignal()
submission_html = EventPluginSignal()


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
