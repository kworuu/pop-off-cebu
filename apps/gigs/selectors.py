from django.db.models import Prefetch

from apps.core.capacity import with_remaining_slots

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