from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.core.decorators import organizer_required
from apps.events.constants import EVENT_CANCELLED
from apps.events.models import Event

from .forms import GigRoleForm
from .models import GigRole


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