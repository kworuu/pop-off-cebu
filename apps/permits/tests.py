from datetime import timedelta

from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.events.tests import EventTestBase, make_event
from apps.vendors.models import BoothTier

from .constants import GAP_EXPIRED, GAP_MISSING, GAP_PENDING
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