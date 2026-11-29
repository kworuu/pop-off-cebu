import os
import shutil
import tempfile
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from apps.events.tests import EventTestBase, make_event
from apps.vendors.models import BoothTier

from .constants import GAP_EXPIRED, GAP_MISSING, GAP_PENDING, MAX_DOCUMENT_BYTES
from .models import BoothTierRequirement, PermitType, VendorCompliance
from .services import vendor_compliance_gaps

User = get_user_model()


class VendorComplianceGapTests(EventTestBase):
    def setUp(self):
        self.event = make_event(self.organizer, self.venue)
        self.event_day = timezone.localtime(self.event.end_at).date()
        self.tier = BoothTier.objects.create(
            event=self.event, name="Hot food", booth_category="HOT_COOKING",
            max_width_m=3, max_depth_m=2, power_watts=800, fee=1500, slots_total=2,
        )
        self.vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")
        self.health = self.permit("HEALTH_T", "Health card")
        self.require(self.health)

    def permit(self, code, name, scope="VENDOR"):
        return PermitType.objects.create(
            code=code, name=name, issuing_office="City Health", scope=scope,
            trigger_rule="ALWAYS", description="",
        )

    def require(self, permit_type, tier=None):
        BoothTierRequirement.objects.create(booth_tier=tier or self.tier, permit_type=permit_type)

    def record(self, permit_type=None, vendor=None, **overrides):
        fields = dict(
            vendor=vendor or self.vendor, permit_type=permit_type or self.health,
            document="permits/vendors/test.pdf", status="VERIFIED",
        )
        fields.update(overrides)
        return VendorCompliance.objects.create(**fields)

    def gaps(self):
        return vendor_compliance_gaps(self.vendor, self.tier)

    def test_tier_with_no_requirements_has_no_gaps(self):
        bare = BoothTier.objects.create(
            event=self.event, name="Bare", booth_category="DRY_GOODS",
            max_width_m=2, max_depth_m=2, fee=0, slots_total=1,
        )
        self.assertEqual(vendor_compliance_gaps(self.vendor, bare), [])

    def test_missing_document(self):
        gaps = self.gaps()
        self.assertEqual([(g.permit_type, g.reason) for g in gaps], [(self.health, GAP_MISSING)])
        self.assertEqual(gaps[0].label, "Not uploaded")

    def test_verified_valid_document_is_covered(self):
        self.record(expires_on=self.event_day + timedelta(days=30))
        self.assertEqual(self.gaps(), [])

    def test_verified_without_expiry_is_covered(self):
        self.record()
        self.assertEqual(self.gaps(), [])

    def test_pending_document_is_a_gap(self):
        self.record(status="PENDING")
        self.assertEqual([g.reason for g in self.gaps()], [GAP_PENDING])

    def test_expired_status_is_a_gap(self):
        self.record(status="EXPIRED")
        self.assertEqual([g.reason for g in self.gaps()], [GAP_EXPIRED])

    def test_verified_but_expires_before_event_is_a_gap(self):
        self.record(expires_on=self.event_day - timedelta(days=1))
        self.assertEqual([g.reason for g in self.gaps()], [GAP_EXPIRED])

    def test_document_expiring_on_the_last_event_day_is_covered(self):
        self.record(expires_on=self.event_day)
        self.assertEqual(self.gaps(), [])

    def test_pending_and_already_expired_reports_expired(self):
        self.record(status="PENDING", expires_on=self.event_day - timedelta(days=5))
        self.assertEqual([g.reason for g in self.gaps()], [GAP_EXPIRED])

    def test_record_without_a_file_counts_as_missing(self):
        self.record(document="")
        self.assertEqual([g.reason for g in self.gaps()], [GAP_MISSING])

    def test_event_scope_permits_are_ignored(self):
        self.record()
        self.require(self.permit("FIRE_T", "Fire clearance", scope="EVENT"))
        self.assertEqual(self.gaps(), [])

    def test_other_vendors_documents_do_not_count(self):
        rival = User.objects.create_user("rival", password="pw-12345-test", role="VENDOR")
        self.record(vendor=rival)
        self.assertEqual([g.reason for g in self.gaps()], [GAP_MISSING])

    def test_only_deficient_permits_are_reported_in_name_order(self):
        sanitary = self.permit("SAN_T", "Sanitary training")
        fire = self.permit("FIRE_V", "Aaa fire safety")
        for permit_type in (sanitary, fire):
            self.require(permit_type)
        self.record()  # health card is fine
        self.record(permit_type=sanitary, status="PENDING")
        names = [g.permit_type.name for g in self.gaps()]
        self.assertEqual(names, ["Aaa fire safety", "Sanitary training"])

    def test_query_count_is_fixed(self):
        for i in range(3):
            self.require(self.permit(f"EXTRA_{i}", f"Extra {i}"))
        with self.assertNumQueries(2):
            vendor_compliance_gaps(self.vendor, self.tier)


# ------------------------------------------------------- vendor documents

_MEDIA = tempfile.mkdtemp(prefix="popoff-test-media-")


def pdf(name="card.pdf", body=b"%PDF-1.4 test document"):
    return SimpleUploadedFile(name, body, content_type="application/pdf")


@override_settings(MEDIA_ROOT=_MEDIA)
class VendorDocumentTests(EventTestBase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(_MEDIA, ignore_errors=True)

    def setUp(self):
        self.vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")
        self.health = PermitType.objects.create(
            code="HEALTH_D", name="Health card", issuing_office="City Health",
            scope="VENDOR", trigger_rule="ALWAYS", description="",
        )
        self.event_permit = PermitType.objects.create(
            code="FIRE_D", name="Fire clearance", issuing_office="BFP",
            scope="EVENT", trigger_rule="ALWAYS", description="",
        )
        self.list_url = reverse("permits:my_documents")
        self.upload_url = reverse("permits:upload", args=[self.health.pk])
        self.future = timezone.localdate() + timedelta(days=200)

    def post(self, **overrides):
        data = {"document": pdf(), "reference_no": "HC-2026-001",
                "expires_on": self.future.isoformat()}
        data.update(overrides)
        return self.client.post(self.upload_url, data)

    def make_record(self, **overrides):
        fields = dict(vendor=self.vendor, permit_type=self.health, reference_no="OLD-1",
                      document="permits/vendors/old.pdf", status="VERIFIED",
                      expires_on=self.future)
        fields.update(overrides)
        return VendorCompliance.objects.create(**fields)

    # --- access
    def test_anonymous_goes_to_login(self):
        for url in (self.list_url, self.upload_url):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302)
            self.assertIn("/login/", response.url)

    def test_non_vendors_are_redirected(self):
        for user in (self.attendee, self.organizer):
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.list_url).status_code, 302)
            self.assertEqual(self.client.get(self.upload_url).status_code, 302)

    def test_event_scope_permit_cannot_be_uploaded(self):
        self.client.force_login(self.vendor)
        url = reverse("permits:upload", args=[self.event_permit.pk])
        self.assertEqual(self.client.get(url).status_code, 404)

    # --- listing
    def test_list_shows_only_vendor_scope_permits(self):
        self.client.force_login(self.vendor)
        response = self.client.get(self.list_url)
        self.assertContains(response, "Health card")
        self.assertNotContains(response, "Fire clearance")
        self.assertContains(response, "Not uploaded")

    def test_list_shows_each_state(self):
        self.client.force_login(self.vendor)
        record = self.make_record()
        self.assertContains(self.client.get(self.list_url), "Verified")
        record.status = "PENDING"
        record.save()
        self.assertContains(self.client.get(self.list_url), "Awaiting verification")
        record.status = "EXPIRED"
        record.save()
        self.assertContains(self.client.get(self.list_url), "Expired")

    def test_nav_link_is_vendor_only(self):
        self.client.force_login(self.vendor)
        self.assertContains(self.client.get(reverse("home:home")), self.list_url)
        self.client.force_login(self.attendee)
        self.assertNotContains(self.client.get(reverse("home:home")), self.list_url)

    # --- upload
    def test_upload_creates_pending_record_for_the_vendor(self):
        self.client.force_login(self.vendor)
        response = self.post()
        self.assertRedirects(response, self.list_url, fetch_redirect_response=False)
        record = VendorCompliance.objects.get()
        self.assertEqual(record.vendor, self.vendor)
        self.assertEqual(record.permit_type, self.health)
        self.assertEqual(record.status, "PENDING")
        self.assertEqual(record.reference_no, "HC-2026-001")
        self.assertTrue(os.path.exists(record.document.path))

    def test_stored_filename_is_random_not_the_original(self):
        self.client.force_login(self.vendor)
        self.post(document=pdf("my-secret-name.pdf"))
        name = VendorCompliance.objects.get().document.name
        self.assertTrue(name.startswith("permits/vendors/"))
        self.assertTrue(name.endswith(".pdf"))
        self.assertNotIn("secret", name)

    def test_vendor_cannot_set_status_or_owner(self):
        other = User.objects.create_user("ven2", password="pw-12345-test", role="VENDOR")
        self.client.force_login(self.vendor)
        self.post(status="VERIFIED", vendor=other.pk, permit_type=self.event_permit.pk)
        record = VendorCompliance.objects.get()
        self.assertEqual(record.status, "PENDING")
        self.assertEqual(record.vendor, self.vendor)
        self.assertEqual(record.permit_type, self.health)

    def test_replacing_the_file_resets_to_pending_and_deletes_the_old_file(self):
        self.client.force_login(self.vendor)
        self.post()
        record = VendorCompliance.objects.get()
        record.status = "VERIFIED"
        record.save()
        old_path = record.document.path
        self.post(document=pdf("new.pdf", b"%PDF-1.7 newer"))
        record.refresh_from_db()
        self.assertEqual(VendorCompliance.objects.count(), 1)
        self.assertEqual(record.status, "PENDING")
        self.assertNotEqual(record.document.path, old_path)
        self.assertFalse(os.path.exists(old_path))
        self.assertTrue(os.path.exists(record.document.path))

    def test_editing_only_the_dates_keeps_the_file_but_resets_to_pending(self):
        self.client.force_login(self.vendor)
        self.post()
        record = VendorCompliance.objects.get()
        record.status = "VERIFIED"
        record.save()
        file_name = record.document.name
        new_expiry = self.future + timedelta(days=100)
        response = self.client.post(self.upload_url, {
            "reference_no": "HC-2026-001", "expires_on": new_expiry.isoformat(),
        })
        self.assertRedirects(response, self.list_url, fetch_redirect_response=False)
        record.refresh_from_db()
        self.assertEqual(record.document.name, file_name)
        self.assertEqual(record.expires_on, new_expiry)
        self.assertEqual(record.status, "PENDING")

    def test_vendors_records_are_separate(self):
        other = User.objects.create_user("ven2", password="pw-12345-test", role="VENDOR")
        self.make_record(vendor=other)
        self.client.force_login(self.vendor)
        self.post()
        self.assertEqual(VendorCompliance.objects.filter(vendor=other).count(), 1)
        self.assertEqual(VendorCompliance.objects.filter(vendor=self.vendor).count(), 1)

    # --- validation
    def assert_rejected(self, response):
        self.assertEqual(response.status_code, 200)
        self.assertEqual(VendorCompliance.objects.count(), 0)

    def test_wrong_extension_is_rejected(self):
        self.client.force_login(self.vendor)
        self.assert_rejected(self.post(document=SimpleUploadedFile("run.exe", b"MZ....")))

    def test_fake_pdf_is_rejected(self):
        self.client.force_login(self.vendor)
        response = self.post(document=SimpleUploadedFile("card.pdf", b"just some text"))
        self.assert_rejected(response)
        self.assertContains(response, "does not look like a real PDF")

    def test_png_and_jpg_signatures_are_accepted(self):
        self.client.force_login(self.vendor)
        png = SimpleUploadedFile("card.png", b"\x89PNG\r\n\x1a\n" + b"0" * 20)
        self.assertEqual(self.post(document=png).status_code, 302)
        VendorCompliance.objects.all().delete()
        jpg = SimpleUploadedFile("card.jpg", b"\xff\xd8\xff\xe0" + b"0" * 20)
        self.assertEqual(self.post(document=jpg).status_code, 302)

    def test_oversized_file_is_rejected(self):
        self.client.force_login(self.vendor)
        big = SimpleUploadedFile("big.pdf", b"%PDF-" + b"0" * MAX_DOCUMENT_BYTES)
        response = self.post(document=big)
        self.assert_rejected(response)
        self.assertContains(response, "larger than 5 MB")

    def test_first_upload_requires_a_file(self):
        self.client.force_login(self.vendor)
        response = self.client.post(self.upload_url, {
            "reference_no": "HC-1", "expires_on": self.future.isoformat()})
        self.assert_rejected(response)

    def test_reference_and_expiry_are_required(self):
        self.client.force_login(self.vendor)
        self.assert_rejected(self.post(reference_no=""))
        self.assert_rejected(self.post(expires_on=""))

    def test_already_expired_date_is_rejected(self):
        self.client.force_login(self.vendor)
        yesterday = timezone.localdate() - timedelta(days=1)
        response = self.post(expires_on=yesterday.isoformat())
        self.assert_rejected(response)
        self.assertContains(response, "already expired")

    def test_expiry_before_issue_date_is_rejected(self):
        self.client.force_login(self.vendor)
        issued = self.future + timedelta(days=5)
        response = self.post(issued_on=issued.isoformat())
        self.assert_rejected(response)
        self.assertContains(response, "after the issue date")

    def test_upload_form_notes_existing_file(self):
        self.make_record()
        self.client.force_login(self.vendor)
        self.assertContains(self.client.get(self.upload_url), "already on record")


# ------------------------------------------------------ admin verification

class VendorComplianceAdminTests(EventTestBase):
    def setUp(self):
        self.admin_user = User.objects.create_superuser("boss", "boss@example.com", "pw-12345-test")
        self.vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")
        self.health = PermitType.objects.create(
            code="HEALTH_A", name="Health card", issuing_office="City Health",
            scope="VENDOR", trigger_rule="ALWAYS", description="",
        )
        self.sanitary = PermitType.objects.create(
            code="SAN_A", name="Sanitary training", issuing_office="City Health",
            scope="VENDOR", trigger_rule="ALWAYS", description="",
        )
        self.future = timezone.localdate() + timedelta(days=200)
        self.changelist = reverse("admin:permits_vendorcompliance_changelist")

    def record(self, permit_type=None, **overrides):
        fields = dict(vendor=self.vendor, permit_type=permit_type or self.health,
                      reference_no="R-1", document="permits/vendors/x.pdf",
                      status="PENDING", expires_on=self.future)
        fields.update(overrides)
        return VendorCompliance.objects.create(**fields)

    def run_action(self, action, *records):
        self.client.force_login(self.admin_user)
        return self.client.post(self.changelist, {
            "action": action, "_selected_action": [r.pk for r in records],
        }, follow=True)

    def status_of(self, record):
        record.refresh_from_db()
        return record.status

    def test_changelist_and_change_page_render(self):
        record = self.record()
        self.client.force_login(self.admin_user)
        response = self.client.get(self.changelist)
        self.assertContains(response, "R-1")
        self.assertContains(response, "OK")  # expiry check column
        change = self.client.get(reverse("admin:permits_vendorcompliance_change", args=[record.pk]))
        self.assertEqual(change.status_code, 200)
        self.assertNotContains(change, 'name="vendor"')  # owner is read-only once created

    def test_verify_marks_eligible_documents(self):
        record = self.record()
        response = self.run_action("verify_documents", record)
        self.assertEqual(self.status_of(record), "VERIFIED")
        self.assertContains(response, "Verified 1 document(s).")
        self.assertNotContains(response, "Skipped")

    def test_verify_skips_documents_without_a_file(self):
        record = self.record(document="")
        response = self.run_action("verify_documents", record)
        self.assertEqual(self.status_of(record), "PENDING")
        self.assertContains(response, "Skipped 1")

    def test_verify_skips_documents_past_their_expiry(self):
        record = self.record(expires_on=timezone.localdate() - timedelta(days=1))
        response = self.run_action("verify_documents", record)
        self.assertEqual(self.status_of(record), "PENDING")
        self.assertContains(response, "past the expiry date")

    def test_verify_accepts_documents_without_an_expiry_date(self):
        record = self.record(expires_on=None)
        self.run_action("verify_documents", record)
        self.assertEqual(self.status_of(record), "VERIFIED")

    def test_verify_mixed_selection_reports_both(self):
        good = self.record()
        bad = self.record(permit_type=self.sanitary, document="")
        response = self.run_action("verify_documents", good, bad)
        self.assertEqual(self.status_of(good), "VERIFIED")
        self.assertEqual(self.status_of(bad), "PENDING")
        self.assertContains(response, "Verified 1 document(s).")
        self.assertContains(response, "Skipped 1")

    def test_mark_expired(self):
        record = self.record(status="VERIFIED")
        response = self.run_action("mark_expired", record)
        self.assertEqual(self.status_of(record), "EXPIRED")
        self.assertContains(response, "Marked 1 document(s) as expired.")

    def test_non_staff_cannot_reach_the_admin(self):
        self.client.force_login(self.vendor)
        response = self.client.get(self.changelist)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/login/", response.url)

    def test_staff_without_permission_is_refused(self):
        staff = User.objects.create_user("staff", password="pw-12345-test", is_staff=True)
        record = self.record()
        self.client.force_login(staff)
        self.assertEqual(self.client.get(self.changelist).status_code, 403)
        self.client.post(self.changelist, {"action": "verify_documents",
                                           "_selected_action": [record.pk]})
        self.assertEqual(self.status_of(record), "PENDING")

    def test_verified_document_closes_the_compliance_gap(self):
        event = make_event(self.organizer, self.venue)
        tier = BoothTier.objects.create(
            event=event, name="Hot food", booth_category="HOT_COOKING",
            max_width_m=3, max_depth_m=2, fee=1500, slots_total=2,
        )
        BoothTierRequirement.objects.create(booth_tier=tier, permit_type=self.health)
        record = self.record()
        self.assertEqual([g.reason for g in vendor_compliance_gaps(self.vendor, tier)], [GAP_PENDING])
        self.run_action("verify_documents", record)
        self.assertEqual(vendor_compliance_gaps(self.vendor, tier), [])
        self.run_action("mark_expired", record)
        self.assertEqual([g.reason for g in vendor_compliance_gaps(self.vendor, tier)], [GAP_EXPIRED])