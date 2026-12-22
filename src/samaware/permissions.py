import rules
from pretalx.submission.rules import orga_can_change_submissions

from . import queries

ACCESS_PERMISSION = 'samaware.access'
SENSITIVE_REQUIREMENT_PERMISSION = 'samaware.access_sensitive_requirements'


@rules.predicate
def is_in_access_team(user, obj):
    event = getattr(obj, 'event', None)
    if not user or user.is_anonymous or not event:
        return False
    return queries.get_access_teams(event).filter(members=user).exists()


@rules.predicate
def is_in_sensitive_requirement_team(user, obj):
    event = getattr(obj, 'event', None)
    if not user or user.is_anonymous or not event:
        return False
    return queries.get_sensitive_requirement_teams(event).filter(members=user).exists()


rules.add_perm(ACCESS_PERMISSION, orga_can_change_submissions | is_in_access_team)
rules.add_perm(
    SENSITIVE_REQUIREMENT_PERMISSION,
    orga_can_change_submissions | (is_in_access_team & is_in_sensitive_requirement_team),
)


def filter_visible_tech_requirements(queryset, event, user):
    """
    Excludes sensitive Tech Requirements from the queryset unless the user may access them.
    """

    if user.has_perm(SENSITIVE_REQUIREMENT_PERMISSION, event):
        return queryset
    return queryset.exclude(sensitive=True)
