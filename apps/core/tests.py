from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.contrib.messages.storage.fallback import FallbackStorage
from django.http import HttpResponse
from django.test import RequestFactory, TestCase

from apps.events.tests import EventTestBase, make_event
from apps.gigs.models import GigApplication, GigRole
from apps.vendors.models import BoothApplication, BoothTier

from .capacity import (
    APPLICANT_WITHDREW, FULL, REVIEWED, review_with_capacity, with_remaining_slots,
    withdraw_with_lock,
)
from .decorators import organizer_required, performer_required, vendor_required

User = get_user_model()


def _request(user):
    request = RequestFactory().get("/")
    request.user = user
    request.session = {}
    request._messages = FallbackStorage(request)
    return request


@organizer_required
def organizer_only(request):
    return HttpResponse("ok")


@vendor_required
def vendor_only(request):
    return HttpResponse("ok")


class RoleDecoratorTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.organizer = User.objects.create_user("org", password="pw-12345-test", role="ORGANIZER")
        cls.vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")

    def test_matching_role_passes(self):
        self.assertEqual(organizer_only(_request(self.organizer)).status_code, 200)
        self.assertEqual(vendor_only(_request(self.vendor)).status_code, 200)

    def test_wrong_role_is_redirected_with_message(self):
        request = _request(self.vendor)
        response = organizer_only(request)
        self.assertEqual(response.status_code, 302)
        self.assertEqual([str(m) for m in request._messages], ["Only event organizers can do that."])

    def test_anonymous_goes_to_login(self):
        # AnonymousUser has no `role`, so login_required must run before the role check.
        response = vendor_only(_request(AnonymousUser()))
        self.assertEqual(response.status_code, 302)


ACTIVE = ("PENDING", "APPROVED", "WAITLISTED")


class CapacityHelperTests(EventTestBase):
    """The shared locked review, exercised on booths and on gigs."""

    def setUp(self):
        self.event = make_event(self.organizer, self.venue)
        self.tier = BoothTier.objects.create(
            event=self.event, name="Dry goods", booth_category="DRY_GOODS",
            max_width_m=2, max_depth_m=2, fee=500, slots_total=1,
        )
        self.role = GigRole.objects.create(
            event=self.event, title="Acoustic set", role_type="ENTERTAINMENT", slots_total=1,
        )

    def vendor(self, name):
        return User.objects.create_user(name, password="pw-12345-test", role="VENDOR")

    def booth(self, name, **overrides):
        fields = dict(booth_tier=self.tier, vendor=self.vendor(name), product_description="Candles")
        fields.update(overrides)
        return BoothApplication.objects.create(**fields)

    def gig(self, name, **overrides):
        applicant = User.objects.create_user(name, password="pw-12345-test", role="PERFORMER")
        fields = dict(gig_role=self.role, applicant=applicant)
        fields.update(overrides)
        return GigApplication.objects.create(**fields)

    def review(self, application, decision, notes=None, parent_field="booth_tier"):
        return review_with_capacity(application, parent_field=parent_field,
                                    decision=decision, notes=notes)

    # --- booths
    def test_approve_within_capacity(self):
        application = self.booth("a")
        outcome = self.review(application, "APPROVED", "Bring a table")
        self.assertEqual(outcome.result, REVIEWED)
        application.refresh_from_db()
        self.assertEqual(application.status, "APPROVED")
        self.assertEqual(application.organizer_notes, "Bring a table")
        self.assertIsNotNone(application.reviewed_at)

    def test_approve_beyond_capacity_changes_nothing(self):
        self.booth("a", status="APPROVED")
        application = self.booth("b", organizer_notes="keep me")
        outcome = self.review(application, "APPROVED", "new note")
        self.assertEqual(outcome.result, FULL)
        self.assertEqual(outcome.parent, self.tier)
        application.refresh_from_db()
        self.assertEqual(application.status, "PENDING")
        self.assertEqual(application.organizer_notes, "keep me")
        self.assertIsNone(application.reviewed_at)

    def test_waitlist_and_reject_work_when_full(self):
        self.booth("a", status="APPROVED")
        for decision in ("WAITLISTED", "REJECTED"):
            application = self.booth(f"b-{decision}")
            self.assertEqual(self.review(application, decision).result, REVIEWED)
            application.refresh_from_db()
            self.assertEqual(application.status, decision)

    def test_reapproving_does_not_count_itself(self):
        application = self.booth("a", status="APPROVED")
        self.assertEqual(self.review(application, "APPROVED", "again").result, REVIEWED)

    def test_withdrawn_application_is_not_reviewed(self):
        application = self.booth("a", status="WITHDRAWN")
        self.assertEqual(self.review(application, "APPROVED").result, APPLICANT_WITHDREW)
        application.refresh_from_db()
        self.assertEqual(application.status, "WITHDRAWN")

    def test_stale_in_memory_copy_is_rechecked_against_the_database(self):
        application = self.booth("a")  # in memory: PENDING
        BoothApplication.objects.filter(pk=application.pk).update(status="WITHDRAWN")
        self.assertEqual(self.review(application, "APPROVED").result, APPLICANT_WITHDREW)

    def test_notes_none_keeps_notes_and_empty_string_clears_them(self):
        application = self.booth("a", organizer_notes="old note")
        self.review(application, "WAITLISTED")
        application.refresh_from_db()
        self.assertEqual(application.organizer_notes, "old note")
        self.review(application, "WAITLISTED", "")
        application.refresh_from_db()
        self.assertEqual(application.organizer_notes, "")

    def test_helper_refuses_to_withdraw(self):
        application = self.booth("a")
        with self.assertRaises(ValueError):
            self.review(application, "WITHDRAWN")
        application.refresh_from_db()
        self.assertEqual(application.status, "PENDING")

    # --- gigs: same rule, different models
    def test_same_rule_applies_to_gig_applications(self):
        first, second = self.gig("p1"), self.gig("p2")
        self.assertEqual(self.review(first, "APPROVED", parent_field="gig_role").result, REVIEWED)
        outcome = self.review(second, "APPROVED", parent_field="gig_role")
        self.assertEqual(outcome.result, FULL)
        self.assertEqual(outcome.parent, self.role)
        second.refresh_from_db()
        self.assertEqual(second.status, "PENDING")

    def test_booth_and_gig_capacity_are_independent(self):
        self.booth("a", status="APPROVED")
        gig = self.gig("p1")
        self.assertEqual(self.review(gig, "APPROVED", parent_field="gig_role").result, REVIEWED)

    # --- withdrawing
    def test_withdraw_active_application(self):
        for status in ACTIVE:
            application = self.booth(f"w-{status}", status=status)
            self.assertTrue(withdraw_with_lock(application, ACTIVE))
            application.refresh_from_db()
            self.assertEqual(application.status, "WITHDRAWN")

    def test_withdraw_refuses_inactive_application(self):
        application = self.booth("a", status="REJECTED")
        self.assertFalse(withdraw_with_lock(application, ACTIVE))
        application.refresh_from_db()
        self.assertEqual(application.status, "REJECTED")

    def test_withdraw_works_for_gigs_and_uses_the_stored_status(self):
        application = self.gig("p1")  # in memory: PENDING
        GigApplication.objects.filter(pk=application.pk).update(status="REJECTED")
        self.assertFalse(withdraw_with_lock(application, ACTIVE))
        GigApplication.objects.filter(pk=application.pk).update(status="PENDING")
        self.assertTrue(withdraw_with_lock(application, ACTIVE))


@performer_required
def performer_only(request):
    return HttpResponse("ok")


class PerformerDecoratorTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.performer = User.objects.create_user("perf", password="pw-12345-test", role="PERFORMER")
        cls.vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")

    def test_performer_passes(self):
        self.assertEqual(performer_only(_request(self.performer)).status_code, 200)

    def test_other_roles_are_redirected_with_message(self):
        request = _request(self.vendor)
        response = performer_only(request)
        self.assertEqual(response.status_code, 302)
        self.assertEqual([str(m) for m in request._messages], ["Only performers can do that."])

    def test_anonymous_goes_to_login_first(self):
        self.assertEqual(performer_only(_request(AnonymousUser())).status_code, 302)


class RemainingSlotsOnGigsTests(EventTestBase):
    def test_only_approved_gig_applications_use_a_slot(self):
        event = make_event(self.organizer, self.venue)
        role = GigRole.objects.create(
            event=event, title="Acoustic set", role_type="ENTERTAINMENT", slots_total=3,
        )
        for i, status in enumerate(("APPROVED", "PENDING", "WAITLISTED", "REJECTED", "WITHDRAWN")):
            performer = User.objects.create_user(f"p{i}", password="pw-12345-test", role="PERFORMER")
            GigApplication.objects.create(gig_role=role, applicant=performer, status=status)
        row = with_remaining_slots(GigRole.objects.filter(pk=role.pk)).get()
        self.assertEqual(row.approved, 1)
        self.assertEqual(row.remaining, 2)

    def test_role_with_no_applications_has_all_slots(self):
        event = make_event(self.organizer, self.venue)
        GigRole.objects.create(event=event, title="Photographer", role_type="MEDIA", slots_total=2)
        row = with_remaining_slots(GigRole.objects.all()).get()
        self.assertEqual((row.approved, row.remaining), (0, 2))