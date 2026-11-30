"""Business rules about gig roles that more than one view needs."""
from django.utils import timezone


def is_accepting_applications(role, today=None):
    """True if performers can apply to `role` right now: the organizer has not
    closed it and its deadline (if any) has not passed. The apply deadline is
    inclusive, so applying on the deadline day itself is still fine. Whether
    the event is published and still ahead is checked separately by the view."""
    today = today or timezone.localdate()
    return role.is_open and (role.apply_by is None or role.apply_by >= today)