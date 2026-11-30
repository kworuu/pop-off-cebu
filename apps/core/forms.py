from django import forms

from .capacity import APPROVED, REJECTED, WAITLISTED


class ApplicationReviewForm(forms.Form):
    """An organizer's decision on one application (booth or gig). WITHDRAWN is
    deliberately not a choice: only the applicant can withdraw."""

    DECISIONS = [
        (APPROVED, "Approve"),
        (WAITLISTED, "Waitlist"),
        (REJECTED, "Reject"),
    ]

    decision = forms.ChoiceField(choices=DECISIONS)
    organizer_notes = forms.CharField(required=False, max_length=500)