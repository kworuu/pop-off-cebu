"""Read helpers for the role dashboards. Each function is one or two queries
however much data there is; views stay thin and templates never query."""
from django.db.models import Count, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.events.constants import (
    EVENT_CANCELLED, EVENT_PUBLISHED, RSVP_GOING, RSVP_INTERESTED, RSVP_SAVED,
)
from apps.events.models import RSVP, Event
from apps.gigs.constants import APPLICATION_APPROVED
from apps.gigs.constants import APPLICATION_PENDING
from apps.gigs.models import GigApplication, GigRole
from apps.permits.constants import (
    DOCUMENT_STATE_LABELS, GAP_EXPIRED, GAP_MISSING, GAP_PENDING, GAP_VERIFIED, PERMIT_SCOPE_VENDOR,
)
from apps.permits.models import EventPermit, PermitType, VendorCompliance
from apps.permits.services import completion_percent, gap_reason
from apps.vendors.models import BoothApplication, BoothTier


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




def vendor_status_tiles(user):
    """[(label, count), ...] for every booth application status, zeros included."""
    rows = (
        BoothApplication.objects.filter(vendor=user)
        .values("status").annotate(n=Count("id"))
    )
    counts = {row["status"]: row["n"] for row in rows}
    return [(label, counts.get(value, 0)) for value, label in BoothApplication.Status.choices]


def vendor_booked_booths(user, now=None):
    """Approved booths on published events that are not over, soonest first."""
    now = now or timezone.now()
    return (
        BoothApplication.objects.filter(
            vendor=user, status=APPLICATION_APPROVED,
            booth_tier__event__status=EVENT_PUBLISHED, booth_tier__event__end_at__gte=now,
        )
        .select_related("booth_tier__event__venue__district")
        .order_by("booth_tier__event__start_at", "booth_tier__name")
    )


def vendor_recent_applications(user, limit=5):
    """The latest applications with their status and the organizer's note."""
    return (
        BoothApplication.objects.filter(vendor=user)
        .select_related("booth_tier__event")
        .order_by("-applied_at")[:limit]
    )


DOCUMENT_STATE_ORDER = (GAP_VERIFIED, GAP_PENDING, GAP_EXPIRED, GAP_MISSING)


def vendor_document_summary(user, today=None):
    """[(label, count), ...] over every vendor-scope permit type: how many of the
    documents a vendor could be asked for are verified, awaiting verification,
    expired, or not uploaded. Two queries."""
    today = today or timezone.localdate()
    records = {r.permit_type_id: r for r in VendorCompliance.objects.filter(vendor=user)}
    counts = dict.fromkeys(DOCUMENT_STATE_ORDER, 0)
    for permit_id in PermitType.objects.filter(scope=PERMIT_SCOPE_VENDOR).values_list("pk", flat=True):
        counts[gap_reason(records.get(permit_id), today) or GAP_VERIFIED] += 1
    return [(DOCUMENT_STATE_LABELS[state], counts[state]) for state in DOCUMENT_STATE_ORDER]



def organizer_summary(user, now=None):
    """(events, tiles) for the organizer dashboard.

    `events` are the organizer's upcoming, non-cancelled events (drafts included),
    soonest first, each carrying: going / interested (RSVPs), booth_slots /
    booth_approved / booth_pending, gig_slots / gig_approved / gig_pending /
    gig_open (open crew positions), permit_total / permit_done / permit_percent.
    Eight queries however many events and applications there are."""
    now = now or timezone.now()
    events = list(
        Event.objects.filter(organizer=user, end_at__gte=now)
        .exclude(status=EVENT_CANCELLED)
        .select_related("venue__district")
        .order_by("start_at")
    )
    ids = [e.pk for e in events]

    rsvps = {
        row["event_id"]: row
        for row in RSVP.objects.filter(event_id__in=ids).values("event_id").order_by().annotate(
            going=Sum("party_size", filter=Q(status=RSVP_GOING)),
            interested=Count("id", filter=Q(status=RSVP_INTERESTED)),
        )
    }
    booth_slots = dict(
        BoothTier.objects.filter(event_id__in=ids).values("event_id").order_by()
        .annotate(n=Sum("slots_total")).values_list("event_id", "n")
    )
    booth_apps = {
        row["booth_tier__event_id"]: row
        for row in BoothApplication.objects.filter(booth_tier__event_id__in=ids)
        .values("booth_tier__event_id").order_by().annotate(
            approved=Count("id", filter=Q(status=APPLICATION_APPROVED)),
            pending=Count("id", filter=Q(status=APPLICATION_PENDING)),
        )
    }
    gig_slots = dict(
        GigRole.objects.filter(event_id__in=ids).values("event_id").order_by()
        .annotate(n=Sum("slots_total")).values_list("event_id", "n")
    )
    gig_apps = {
        row["gig_role__event_id"]: row
        for row in GigApplication.objects.filter(gig_role__event_id__in=ids)
        .values("gig_role__event_id").order_by().annotate(
            approved=Count("id", filter=Q(status=APPLICATION_APPROVED)),
            pending=Count("id", filter=Q(status=APPLICATION_PENDING)),
        )
    }
    permits = {
        row["event_id"]: row
        for row in EventPermit.objects.filter(event_id__in=ids).values("event_id").order_by().annotate(
            total=Count("id"), done=Count("id", filter=Q(status=EventPermit.Status.APPROVED)),
        )
    }

    for event in events:
        r = rsvps.get(event.pk, {})
        event.going = r.get("going") or 0
        event.interested = r.get("interested") or 0
        b = booth_apps.get(event.pk, {})
        event.booth_slots = booth_slots.get(event.pk, 0)
        event.booth_approved = b.get("approved", 0)
        event.booth_pending = b.get("pending", 0)
        g = gig_apps.get(event.pk, {})
        event.gig_slots = gig_slots.get(event.pk, 0)
        event.gig_approved = g.get("approved", 0)
        event.gig_pending = g.get("pending", 0)
        event.gig_open = max(event.gig_slots - event.gig_approved, 0)
        p = permits.get(event.pk, {})
        event.permit_total = p.get("total", 0)
        event.permit_done = p.get("done", 0)
        event.permit_percent = completion_percent(event.permit_done, event.permit_total)

    tiles = [
        ("Upcoming events", len(events)),
        ("People going", sum(e.going for e in events)),
        ("To review", sum(e.booth_pending + e.gig_pending for e in events)),
        ("Permits outstanding", sum(e.permit_total - e.permit_done for e in events)),
    ]
    return events, tiles