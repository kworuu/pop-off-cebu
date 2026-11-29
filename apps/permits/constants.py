PERMIT_SCOPE_EVENT = "EVENT"
PERMIT_SCOPE_VENDOR = "VENDOR"
GAP_MISSING = "MISSING"
GAP_PENDING = "PENDING"
GAP_EXPIRED = "EXPIRED"
GAP_LABELS = {
    GAP_MISSING: "Not uploaded",
    GAP_PENDING: "Awaiting verification",
    GAP_EXPIRED: "Expired or expires before the event",
}

GAP_VERIFIED = "VERIFIED"  # not a gap: the document is good (used for display)
DOCUMENT_STATE_LABELS = {**GAP_LABELS, GAP_VERIFIED: "Verified"}

# Vendor document uploads.
MAX_DOCUMENT_BYTES = 5 * 1024 * 1024
ALLOWED_DOCUMENT_EXTENSIONS = (".pdf", ".jpg", ".jpeg", ".png")