"""
Compliance engine, step 1: turn an event's flags into a permit checklist.

Each PermitType row carries a `trigger_rule` code. This module maps each
code to a predicate over the event. Adding a new rule means adding one
entry to TRIGGER_RULES and one PermitType row; no view code changes.

generate_event_permits() is additive and idempotent. It never deletes or
downgrades an EventPermit, because an organizer may already have filed
paperwork for a permit that a later edit made "unnecessary".
"""
import logging
from dataclasses import dataclass

from django.utils import timezone

from .constants import (
    GAP_EXPIRED, GAP_LABELS, GAP_MISSING, GAP_PENDING,
    PERMIT_SCOPE_EVENT, PERMIT_SCOPE_VENDOR,
)
from .models import EventPermit, PermitType, VendorCompliance

logger = logging.getLogger(__name__)

TRIGGER_RULES = {
    "ALWAYS": lambda e: True,
    "HAS_FOOD": lambda e: bool(e.has_food_stalls),
    "ROAD_CLOSURE": lambda e: bool(e.involves_road_closure),
    "TICKETED": lambda e: bool(e.is_ticketed),
    "CROWD_100": lambda e: (e.expected_attendance or 0) >= 100,
    "CROWD_500": lambda e: (e.expected_attendance or 0) > 500,
}


def required_permit_types(event):
    """PermitType rows (event scope) whose trigger matches this event."""
    matched = []
    for permit_type in PermitType.objects.filter(scope=PERMIT_SCOPE_EVENT).order_by("name"):
        rule = TRIGGER_RULES.get(permit_type.trigger_rule)
        if rule is None:
            logger.warning(
                "PermitType %s has unknown trigger_rule %r; skipped.",
                permit_type.code,
                permit_type.trigger_rule,
            )
            continue
        if rule(event):
            matched.append(permit_type)
    return matched


def generate_event_permits(event):
    """Create any missing EventPermit rows. Returns the newly created ones."""
    created = []
    for permit_type in required_permit_types(event):
        obj, was_created = EventPermit.objects.get_or_create(
            event=event, permit_type=permit_type
        )
        if was_created:
            created.append(obj)
    return created


# ---------------------------------------------------------------------------
# Compliance engine, step 2: does a vendor hold what a booth tier requires?
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ComplianceGap:
    """One required document a vendor cannot yet show for a booth tier."""

    permit_type: PermitType
    reason: str  # one of the GAP_* constants

    @property
    def label(self):
        return GAP_LABELS[self.reason]


def gap_reason(record, event_day):
    """Why `record` does not satisfy a requirement, or None if it does.

    A document is good only if a file is attached, staff verified it, and it
    is still valid on the last day of the event (so a card that expires the
    day before the event is flagged now, not on the day).
    """
    if record is None or not record.document:
        return GAP_MISSING
    if record.status == VendorCompliance.Status.EXPIRED:
        return GAP_EXPIRED
    if record.expires_on and record.expires_on < event_day:
        return GAP_EXPIRED
    if record.status != VendorCompliance.Status.VERIFIED:
        return GAP_PENDING
    return None


def vendor_compliance_gaps(vendor, tier):
    """ComplianceGap list for `vendor` against `tier`, ordered by permit name.

    Empty means the vendor is fully covered. Only vendor-scope permits count.
    Uses two queries (required permits, the vendor's records) regardless of
    how many permits the tier requires.
    """
    required = list(tier.required_permits.filter(scope=PERMIT_SCOPE_VENDOR))
    if not required:
        return []
    records = {
        record.permit_type_id: record
        for record in VendorCompliance.objects.filter(vendor=vendor, permit_type__in=required)
    }
    event_day = timezone.localtime(tier.event.end_at).date()
    gaps = []
    for permit_type in required:
        reason = gap_reason(records.get(permit_type.pk), event_day)
        if reason:
            gaps.append(ComplianceGap(permit_type=permit_type, reason=reason))
    return gaps


def attach_compliance_gaps(tiers, event):
    """Set `compliance_gaps` (a list of ComplianceGap) on every application of `tiers`.

    `tiers` must be the evaluated tiers of `event`, each with `applications` and
    `vendor_requirements` prefetched (see vendors.selectors.tiers_with_applications).
    One query for all vendors' documents, however many applications there are.
    """
    tiers = list(tiers)
    vendor_ids = {a.vendor_id for tier in tiers for a in tier.applications.all()}
    permit_ids = {p.pk for tier in tiers for p in tier.vendor_requirements}
    records = {}
    if vendor_ids and permit_ids:
        records = {
            (r.vendor_id, r.permit_type_id): r
            for r in VendorCompliance.objects.filter(
                vendor_id__in=vendor_ids, permit_type_id__in=permit_ids
            )
        }
    event_day = timezone.localtime(event.end_at).date()
    for tier in tiers:
        for application in tier.applications.all():
            gaps = []
            for permit_type in tier.vendor_requirements:
                reason = gap_reason(records.get((application.vendor_id, permit_type.pk)), event_day)
                if reason:
                    gaps.append(ComplianceGap(permit_type=permit_type, reason=reason))
            application.compliance_gaps = gaps




def completion_percent(done, total):
    """Whole-number percentage of permits approved, or None when there are none."""
    if not total:
        return None
    return round(100 * done / total)