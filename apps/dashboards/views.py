from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from apps.core.decorators import attendee_required, performer_required

from . import selectors

# Where /dashboard/ sends each role. Organizer and Vendor dashboards arrive in
# the next steps; until then they land on their existing working pages.
ROLE_HOME = {
    "PERFORMER": "dashboards:performer",
    "ATTENDEE": "dashboards:attendee",
    "ORGANIZER": "events:mine",
    "VENDOR": "vendors:my_applications",
}


@login_required
def dashboard_home(request):
    return redirect(ROLE_HOME.get(request.user.role, "events:list"))


@performer_required
def performer_dashboard(request):
    return render(request, "dashboards/performer.html", {
        "tiles": selectors.performer_status_tiles(request.user),
        "schedule": selectors.performer_schedule(request.user),
    })


@attendee_required
def attendee_dashboard(request):
    groups, people_going = selectors.attendee_rsvp_groups(request.user)
    return render(request, "dashboards/attendee.html", {
        "groups": groups, "people_going": people_going,
        "has_any": any(rsvps for _, rsvps in groups),
    })
