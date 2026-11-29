from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.core.decorators import vendor_required

from .constants import DOCUMENT_STATE_LABELS, GAP_VERIFIED, PERMIT_SCOPE_VENDOR
from .forms import VendorDocumentForm
from .models import PermitType, VendorCompliance
from .services import gap_reason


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