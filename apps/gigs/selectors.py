from django.db.models import Prefetch, Q
from django.utils import timezone

from apps.core.capacity import with_remaining_slots
from apps.events.constants import EVENT_PUBLISHED

from .models import GigApplication, GigRole


def roles_with_applications(event):
    """Gig roles of one event, each with its applications (oldest first) and
    `approved`/`remaining` counts. Two queries however many applications exist."""
    applications = GigApplication.objects.select_related("applicant__profile__district").order_by("applied_at")
    return (
        with_remaining_slots(GigRole.objects.filter(event=event))
        .order_by("title")
        .prefetch_related(Prefetch("applications", queryset=applications))
    )


def open_gig_roles(now=None, today=None):
    """JOIN: gig role + event + venue + district in one query, for the public
    directory. Only roles a performer could apply to right now: the organizer
    has not closed it, the deadline (inclusive) has not passed, and the event
    is published and not over."""
    now = now or timezone.now()
    today = today or timezone.localdate()
    return (
        with_remaining_slots(GigRole.objects)
        .select_related("event__venue__district")
        .filter(event__status=EVENT_PUBLISHED, event__end_at__gte=now, is_open=True)
        .filter(Q(apply_by__isnull=True) | Q(apply_by__gte=today))
        .order_by("event__start_at", "title")
    )