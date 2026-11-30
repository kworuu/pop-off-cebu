from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.core.capacity import withdraw_with_lock
from apps.core.decorators import organizer_required, performer_required
from apps.events.constants import EVENT_CANCELLED, EVENT_PUBLISHED
from apps.events.models import Event

from .constants import (
    ACTIVE_APPLICATION_STATUSES, APPLICATION_PENDING, APPLICATION_WITHDRAWN,
)
from .forms import GigApplicationForm, GigRoleForm
from .models import GigApplication, GigRole
from .rules import is_accepting_applications


@organizer_required
def role_create(request, slug):
    event = get_object_or_404(Event, slug=slug, organizer=request.user)
    if event.status == EVENT_CANCELLED:
        messages.error(request, "This event is cancelled, so you can't add gig roles to it.")
        return redirect("events:detail", slug=slug)
    form = GigRoleForm(request.POST or None, event=event)
    if request.method == "POST" and form.is_valid():
        role = form.save(commit=False)
        role.event = event
        role.save()
        messages.success(request, "Gig role added.")
        return redirect("events:detail", slug=slug)
    return render(request, "gigs/role_form.html", {"form": form, "event": event, "role": None})


@organizer_required
def role_edit(request, pk):
    role = get_object_or_404(GigRole.objects.select_related("event"), pk=pk, event__organizer=request.user)
    form = GigRoleForm(request.POST or None, instance=role, event=role.event)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Gig role updated.")
        return redirect("events:detail", slug=role.event.slug)
    return render(request, "gigs/role_form.html", {"form": form, "event": role.event, "role": role})


@organizer_required
@require_POST
def role_delete(request, pk):
    role = get_object_or_404(GigRole.objects.select_related("event"), pk=pk, event__organizer=request.user)
    slug = role.event.slug
    if role.applications.exists():
        messages.error(
            request,
            "This role has applications. Close it instead by unticking \"Open for applications\", "
            "or reject or withdraw every application first.",
        )
    else:
        role.delete()
        messages.success(request, "Gig role deleted.")
    return redirect("events:detail", slug=slug)


# ----------------------------------------------------------- performer views

@performer_required
def apply_to_role(request, pk):
    role = get_object_or_404(
        GigRole.objects.select_related("event__venue__district"),
        pk=pk, event__status=EVENT_PUBLISHED,
    )
    event = role.event
    if event.end_at < timezone.now():
        messages.error(request, "This event has already ended.")
        return redirect("events:detail", slug=event.slug)
    if not is_accepting_applications(role):
        messages.error(request, "This role is no longer taking applications.")
        return redirect("events:detail", slug=event.slug)

    existing = GigApplication.objects.filter(gig_role=role, applicant=request.user).first()
    if existing and existing.status != APPLICATION_WITHDRAWN:
        messages.error(request, "You already applied to this role.")
        return redirect("gigs:my_applications")

    # A withdrawn application is re-opened (same row) instead of duplicated.
    profile_incomplete = not request.user.profile.business_or_stage_name.strip()
    form = GigApplicationForm(request.POST or None, instance=existing)
    if request.method == "POST" and form.is_valid():
        if profile_incomplete:
            messages.error(request, "Add your stage name in Settings before applying.")
        else:
            application = form.save(commit=False)
            application.gig_role = role
            application.applicant = request.user
            application.status = APPLICATION_PENDING
            application.reviewed_at = None
            application.organizer_notes = ""  # a fresh application starts without old notes
            application.save()
            messages.success(request, "Application submitted.")
            return redirect("gigs:my_applications")
    return render(request, "gigs/apply_form.html", {
        "form": form, "role": role, "event": event, "profile_incomplete": profile_incomplete,
    })


@performer_required
def my_applications(request):
    now = timezone.now()
    today = timezone.localdate()
    applications = list(
        GigApplication.objects.filter(applicant=request.user)
        .select_related("gig_role__event__venue__district")
        .order_by("-applied_at")
    )
    for application in applications:
        role = application.gig_role
        application.can_reapply = (
            application.status == APPLICATION_WITHDRAWN
            and role.event.status == EVENT_PUBLISHED
            and role.event.end_at > now
            and is_accepting_applications(role, today)
        )
    return render(request, "gigs/my_applications.html", {
        "applications": applications,
        "active_statuses": ACTIVE_APPLICATION_STATUSES,
    })


@performer_required
@require_POST
def withdraw_application(request, pk):
    application = get_object_or_404(GigApplication, pk=pk, applicant=request.user)
    if withdraw_with_lock(application, ACTIVE_APPLICATION_STATUSES):
        messages.success(request, "Application withdrawn.")
    else:
        messages.error(request, "This application can't be withdrawn.")
    return redirect("gigs:my_applications")