"""Locked review and withdrawal of applications, shared by booths and gigs.

Both kinds of application point at a parent with `slots_total` (a BoothTier or
a GigRole) and share the status strings below, so the capacity rule lives here
once instead of being copied into every feature slice.

The row locks (`select_for_update`) stop two requests from both taking the last
slot. They work on PostgreSQL; SQLite ignores them, so the tests prove the rule
but not the locking under real concurrent load.
"""
from dataclasses import dataclass

from django.db import transaction
from django.db.models import Count, F, Q
from django.utils import timezone

APPROVED = "APPROVED"
WAITLISTED = "WAITLISTED"
REJECTED = "REJECTED"
WITHDRAWN = "WITHDRAWN"

# What happened to a review request.
REVIEWED = "reviewed"
APPLICANT_WITHDREW = "applicant_withdrew"
FULL = "full"


def with_remaining_slots(parents):
    """Annotate booth tiers or gig roles with `approved` (approved applications)
    and `remaining` (slots left). Pending, waitlisted, rejected and withdrawn
    applications never use a slot. This is the one place that rule is written
    down. Works on any model with `slots_total` and an `applications` relation."""
    return parents.annotate(
        approved=Count("applications", filter=Q(applications__status=APPROVED)),
    ).annotate(remaining=F("slots_total") - F("approved"))


@dataclass(frozen=True)
class ReviewOutcome:
    result: str          # REVIEWED, APPLICANT_WITHDREW or FULL
    application: object  # the freshly locked application row
    parent: object       # the freshly locked tier or role


def review_with_capacity(application, *, parent_field, decision, notes=None):
    """Apply an organizer's decision to `application`.

    `parent_field` names the foreign key to the parent ("booth_tier" or
    "gig_role"). Waitlisting and rejecting always work; approving needs a free
    slot, not counting the application itself. `notes=None` leaves the stored
    notes alone, while an empty string clears them.

    Never use this to withdraw: only the applicant can do that.
    """
    if decision == WITHDRAWN:
        raise ValueError("Organizers cannot withdraw an application.")

    model = type(application)
    parent_model = model._meta.get_field(parent_field).related_model
    with transaction.atomic():
        # Lock the parent first, then re-read the application, so every check
        # below uses fresh data. Withdrawals take the same application lock.
        parent = parent_model.objects.select_for_update().get(
            pk=getattr(application, f"{parent_field}_id")
        )
        application = model.objects.select_for_update().get(pk=application.pk)

        if application.status == WITHDRAWN:
            return ReviewOutcome(APPLICANT_WITHDREW, application, parent)
        if decision == APPROVED:
            taken = (
                model.objects
                .filter(**{parent_field: parent, "status": APPROVED})
                .exclude(pk=application.pk)
                .count()
            )
            if taken >= parent.slots_total:
                return ReviewOutcome(FULL, application, parent)

        application.status = decision
        application.reviewed_at = timezone.now()
        fields = ["status", "reviewed_at"]
        if notes is not None:
            application.organizer_notes = notes
            fields.append("organizer_notes")
        application.save(update_fields=fields)
    return ReviewOutcome(REVIEWED, application, parent)


def withdraw_with_lock(application, active_statuses):
    """Withdraw `application` if its stored status is one of `active_statuses`.

    Returns True if it was withdrawn, False if it was not withdrawable (for
    example already rejected). Takes the same row lock as the review, so a
    withdrawal and a review that land together are applied one after the other
    instead of overwriting each other.
    """
    model = type(application)
    with transaction.atomic():
        locked = model.objects.select_for_update().get(pk=application.pk)
        if locked.status not in active_statuses:
            return False
        locked.status = WITHDRAWN
        locked.save(update_fields=["status"])
    return True