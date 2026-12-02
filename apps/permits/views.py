from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.core.decorators import organizer_required, vendor_required
from apps.events.models import Event

from .constants import DOCUMENT_STATE_LABELS, GAP_VERIFIED, PERMIT_SCOPE_VENDOR
from .forms import EventPermitForm, VendorDocumentForm
from .models import EventPermit, PermitType, VendorCompliance
from .services import completion_percent, gap_reason


@vendor_required
def my_documents(request):
    today = timezone.localdate()
    records = {r.permit_type_id: r for r in VendorCompliance.objects.filter(vendor=request.user)}
    rows = []
    for permit in PermitType.objects.filter(scope=PERMIT_SCOPE_VENDOR):
        record = records.get(permit.pk)
        state = gap_reason(record, today) or GAP_VERIFIED
        rows.append({
            "permit": permit,
            "record": record,
            "state": state,
            "state_label": DOCUMENT_STATE_LABELS[state],
        })
    return render(request, "permits/my_documents.html", {"rows": rows})


@vendor_required
def upload_document(request, permit_pk):
    permit = get_object_or_404(PermitType, pk=permit_pk, scope=PERMIT_SCOPE_VENDOR)
    record = VendorCompliance.objects.filter(vendor=request.user, permit_type=permit).first()
    old_name = record.document.name if record and record.document else ""

    form = VendorDocumentForm(request.POST or None, request.FILES or None, instance=record)
    if request.method == "POST" and form.is_valid():
        document = form.save(commit=False)
        document.vendor = request.user
        document.permit_type = permit
        document.status = VendorCompliance.Status.PENDING  # staff must (re-)verify
        document.save()
        if old_name and old_name != document.document.name:
            document.document.storage.delete(old_name)
        messages.success(request, "Document saved. It counts once staff verify it.")
        return redirect("permits:my_documents")
    return render(request, "permits/document_form.html", {
        "form": form, "permit": permit, "record": record,
    })



# --------------------------------------------------- organizer permit progress

@organizer_required
def event_permits(request, slug):
    event = get_object_or_404(Event, slug=slug, organizer=request.user)
    permits = list(
        EventPermit.objects.filter(event=event)
        .select_related("permit_type").order_by("permit_type__name")
    )
    done = sum(1 for p in permits if p.status == EventPermit.Status.APPROVED)
    return render(request, "permits/event_permits.html", {
        "event": event, "permits": permits,
        "done": done, "total": len(permits), "percent": completion_percent(done, len(permits)),
    })


@organizer_required
def event_permit_edit(request, slug, pk):
    event = get_object_or_404(Event, slug=slug, organizer=request.user)
    permit = get_object_or_404(EventPermit.objects.select_related("permit_type"), pk=pk, event=event)
    old_name = permit.document.name if permit.document else ""

    form = EventPermitForm(request.POST or None, request.FILES or None, instance=permit)
    if request.method == "POST" and form.is_valid():
        saved = form.save(commit=False)
        now = timezone.now()
        if saved.status in (EventPermit.Status.SUBMITTED, EventPermit.Status.APPROVED) and not saved.submitted_at:
            saved.submitted_at = now
        saved.approved_at = (saved.approved_at or now) if saved.status == EventPermit.Status.APPROVED else None
        saved.save()
        if old_name and old_name != saved.document.name:
            saved.document.storage.delete(old_name)
        messages.success(request, f"{permit.permit_type.name} updated.")
        return redirect("permits:event_permits", slug=event.slug)
    return render(request, "permits/event_permit_form.html", {"form": form, "event": event, "permit": permit})