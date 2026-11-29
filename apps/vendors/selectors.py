from django.db.models import Count, F, Prefetch, Q, Subquery
from django.utils import timezone

from apps.events.constants import EVENT_PUBLISHED
from apps.permits.constants import PERMIT_SCOPE_VENDOR
from apps.permits.models import PermitType
from apps.events.models import Event
from .constants import APPLICATION_APPROVED
from .models import BoothApplication, BoothTier


def with_remaining_slots(tiers):
    """Annotate booth tiers with `approved` (approved applications) and `remaining`
    (slots left). Pending, waitlisted, rejected and withdrawn applications never
    use a slot. This is the one place that rule is written down."""
    return tiers.annotate(
        approved=Count("applications", filter=Q(applications__status=APPLICATION_APPROVED)),
    ).annotate(remaining=F("slots_total") - F("approved"))


def open_booth_tiers():
    """JOIN: booth tier + event + venue + district in one query."""
    return (
        with_remaining_slots(BoothTier.objects)
        .select_related("event__venue__district")
        .filter(event__status=EVENT_PUBLISHED, event__end_at__gte=timezone.now())
        .order_by("event__start_at", "fee")
    )


def events_needing_vendors(organizer):
    """SUBQUERY: events with at least one tier that has no applications."""
    tiers_with_applications = BoothApplication.objects.values("booth_tier_id")
    event_ids = (
        BoothTier.objects
        .exclude(id__in=Subquery(tiers_with_applications))
        .values("event_id")
    )
    return (
        Event.objects
        .filter(organizer=organizer, id__in=Subquery(event_ids))
        .select_related("venue__district")
        .order_by("start_at")
    )


def tiers_with_applications(event):
    """Booth tiers of one event, each with its applications (oldest first), an
    `approved` count and its vendor-scope `vendor_requirements`. Three queries in
    total, however many applications exist."""
    applications = BoothApplication.objects.select_related("vendor__profile").order_by("applied_at")
    return (
        with_remaining_slots(BoothTier.objects.filter(event=event))
        .prefetch_related(
            Prefetch("applications", queryset=applications),
            Prefetch(
                "required_permits",
                queryset=PermitType.objects.filter(scope=PERMIT_SCOPE_VENDOR),
                to_attr="vendor_requirements",
            ),
        )
    )