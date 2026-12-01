"""Read helpers for the role dashboards. Each function is one or two queries
however much data there is; views stay thin and templates never query."""
from django.db.models import Count, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.events.constants import EVENT_PUBLISHED, RSVP_GOING, RSVP_INTERESTED, RSVP_SAVED
from apps.events.models import RSVP
from apps.gigs.constants import APPLICATION_APPROVED
from apps.gigs.models import GigApplication


def performer_status_tiles(user):
    """[(label, count), ...] for every gig application status, zeros included."""
    rows = (
        GigApplication.objects.filter(applicant=user)
        .values("status").annotate(n=Count("id"))
    )
    counts = {row["status"]: row["n"] for row in rows}
    return [(label, counts.get(value, 0)) for value, label in GigApplication.Status.choices]


def performer_schedule(user, now=None):
    """Approved gigs on published events that are not over, soonest first.
    `when` is the role's call time, or the event start when none was set."""
    now = now or timezone.now()
    return (
        GigApplication.objects.filter(
            applicant=user, status=APPLICATION_APPROVED,
            gig_role__event__status=EVENT_PUBLISHED, gig_role__event__end_at__gte=now,
        )
        .select_related("gig_role__event__venue__district")
        .annotate(when=Coalesce("gig_role__call_time", "gig_role__event__start_at"))
        .order_by("when", "gig_role__title")
    )


RSVP_GROUPS = [
    (RSVP_GOING, "Going"),
    (RSVP_INTERESTED, "Interested"),
    (RSVP_SAVED, "Saved for later"),
]


def attendee_rsvp_groups(user, now=None):
    """([(label, [rsvp, ...]), ...], people_going) for upcoming published events.
    One query; `people_going` adds up the party sizes of the GOING RSVPs."""
    now = now or timezone.now()
    rsvps = list(
        RSVP.objects.filter(user=user, event__status=EVENT_PUBLISHED, event__end_at__gte=now)
        .select_related("event__venue__district")
        .order_by("event__start_at")
    )
    groups = [
        (label, [r for r in rsvps if r.status == value]) for value, label in RSVP_GROUPS
    ]
    people_going = sum(r.party_size for r in rsvps if r.status == RSVP_GOING)
    return groups, people_going
