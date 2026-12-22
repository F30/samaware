import rules
from pretalx.submission.rules import orga_can_change_submissions

from . import queries

ACCESS_PERMISSION = 'samaware.access'


@rules.predicate
def is_in_access_team(user, obj):
    event = getattr(obj, 'event', None)
    if not user or user.is_anonymous or not event:
        return False
    return queries.get_access_teams(event).filter(members=user).exists()


rules.add_perm(ACCESS_PERMISSION, orga_can_change_submissions | is_in_access_team)
