from django.contrib.auth import get_user_model
from django.urls import reverse
from django.test import SimpleTestCase
from django.utils import timezone
from django.db import IntegrityError, transaction

from datetime import timedelta
from apps.events.tests import EventTestBase, make_event
from .models import BoothApplication, BoothTier
from apps.permits.models import BoothTierRequirement, PermitType, VendorCompliance
from apps.permits.services import attach_compliance_gaps
from .forms import BoothApplicationForm
from .selectors import events_needing_vendors, open_booth_tiers
from .selectors import tiers_with_applications
from apps.core.forms import ApplicationReviewForm
from .forms import BoothApplicationForm, BoothTierForm

User = get_user_model()


def make_tier(event, **overrides):
    fields = dict(event=event, name="Dry goods", booth_category="DRY_GOODS",
                  max_width_m=2, max_depth_m=2, power_watts=0, fee=500, slots_total=2)
    fields.update(overrides)
    return BoothTier.objects.create(**fields)


class TierManagementTests(EventTestBase):
    def setUp(self):
        self.event = make_event(self.organizer, self.venue)
        self.create_url = reverse("vendors:tier_create", args=[self.event.slug])

    def payload(self, **overrides):
        data = {"name": "Hot food", "booth_category": "HOT_COOKING",
                "max_width_m": "3", "max_depth_m": "2", "power_watts": 800,
                "fee": "1500", "slots_total": 4, "guidelines": ""}
        data.update(overrides)
        return data

    def test_owner_can_create_tier(self):
        self.client.force_login(self.organizer)
        response = self.client.post(self.create_url, self.payload())
        self.assertEqual(response.status_code, 302)
        self.assertEqual(BoothTier.objects.filter(event=self.event).count(), 1)

    def test_attendee_cannot_create_tier(self):
        self.client.force_login(self.attendee)
        self.client.post(self.create_url, self.payload())
        self.assertEqual(BoothTier.objects.count(), 0)

    def test_other_organizer_gets_404(self):
        other = User.objects.create_user("org2", password="pw-12345-test", role="ORGANIZER")
        self.client.force_login(other)
        self.assertEqual(self.client.get(self.create_url).status_code, 404)

    def test_invalid_dimensions_rejected(self):
        self.client.force_login(self.organizer)
        response = self.client.post(self.create_url, self.payload(max_width_m="0"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(BoothTier.objects.count(), 0)

    def test_non_owner_cannot_edit(self):
        tier = make_tier(self.event)
        other = User.objects.create_user("org2", password="pw-12345-test", role="ORGANIZER")
        self.client.force_login(other)
        response = self.client.get(reverse("vendors:tier_edit", args=[tier.pk]))
        self.assertEqual(response.status_code, 404)

    def test_delete_blocked_when_applications_exist(self):
        tier = make_tier(self.event)
        vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")
        BoothApplication.objects.create(booth_tier=tier, vendor=vendor, product_description="Candles")
        self.client.force_login(self.organizer)
        self.client.post(reverse("vendors:tier_delete", args=[tier.pk]))
        self.assertTrue(BoothTier.objects.filter(pk=tier.pk).exists())

    def test_delete_works_without_applications(self):
        tier = make_tier(self.event)
        self.client.force_login(self.organizer)
        self.client.post(reverse("vendors:tier_delete", args=[tier.pk]))
        self.assertFalse(BoothTier.objects.filter(pk=tier.pk).exists())

    def test_detail_shows_remaining_slots(self):
        tier = make_tier(self.event, slots_total=2)
        vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")
        BoothApplication.objects.create(booth_tier=tier, vendor=vendor,
                                        product_description="Candles", status="APPROVED")
        response = self.client.get(reverse("events:detail", args=[self.event.slug]))
        self.assertEqual(response.context["booth_tiers"][0].remaining, 1)

from .selectors import events_needing_vendors, open_booth_tiers


class QueryFeatureTests(EventTestBase):
    def test_booth_directory_joins_event_and_district(self):
        event = make_event(self.organizer, self.venue)
        make_tier(event)
        with self.assertNumQueries(1):
            rows = list(open_booth_tiers())
            self.assertEqual(rows[0].event.venue.district.name, "Cebu City")

    def test_needs_vendors_excludes_tiers_with_applications(self):
        event = make_event(self.organizer, self.venue)
        tier = make_tier(event)
        self.assertEqual(list(events_needing_vendors(self.organizer)), [event])
        vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")
        BoothApplication.objects.create(booth_tier=tier, vendor=vendor, product_description="x")
        self.assertEqual(list(events_needing_vendors(self.organizer)), [])

class CancelledEventGuardTests(EventTestBase):
    def test_cannot_add_tier_to_cancelled_event(self):
        event = make_event(self.organizer, self.venue, status="CANCELLED")
        self.client.force_login(self.organizer)
        url = reverse("vendors:tier_create", args=[event.slug])
        data = {"name": "Late", "booth_category": "DRY_GOODS", "max_width_m": "2",
                "max_depth_m": "2", "power_watts": 0, "fee": "100", "slots_total": 1,
                "guidelines": ""}
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(BoothTier.objects.count(), 0)


class NavTests(EventTestBase):
    def test_needs_vendors_link_only_for_organizers(self):
        link = reverse("vendors:needs_vendors")
        self.client.force_login(self.attendee)
        self.assertNotContains(self.client.get(reverse("home:home")), link)
        self.client.force_login(self.organizer)
        self.assertContains(self.client.get(reverse("home:home")), link)

class BoothApplicationFormTests(SimpleTestCase):
    def test_valid_description(self):
        form = BoothApplicationForm({"product_description": "Hand-poured soy candles"})
        self.assertTrue(form.is_valid())

    def test_short_description_is_rejected(self):
        form = BoothApplicationForm({"product_description": "too short"})
        self.assertFalse(form.is_valid())
        self.assertIn("at least 10 characters", form.errors["product_description"][0])

    def test_blank_description_is_rejected(self):
        form = BoothApplicationForm({"product_description": "          "})
        self.assertFalse(form.is_valid())

    def test_description_is_stripped(self):
        form = BoothApplicationForm({"product_description": "  Hand-poured soy candles  "})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["product_description"], "Hand-poured soy candles")

class ApplicationTestBase(EventTestBase):
    def setUp(self):
        self.event = make_event(self.organizer, self.venue)
        self.tier = make_tier(self.event, slots_total=1)
        self.vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")
        self.vendor.profile.business_or_stage_name = "Kiko Candles"
        self.vendor.profile.save()
        self.apply_url = reverse("vendors:apply", args=[self.tier.pk])
        self.list_url = reverse("vendors:my_applications")

    def apply(self, description="Hand-poured soy candles"):
        return self.client.post(self.apply_url, {"product_description": description})


class ApplyTests(ApplicationTestBase):
    def test_anonymous_is_redirected_to_login(self):
        response = self.apply()
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.url)
        self.assertEqual(BoothApplication.objects.count(), 0)

    def test_attendee_and_organizer_cannot_apply(self):
        for user in (self.attendee, self.organizer):
            self.client.force_login(user)
            self.assertEqual(self.apply().status_code, 302)
        self.assertEqual(BoothApplication.objects.count(), 0)

    def test_vendor_can_apply(self):
        self.client.force_login(self.vendor)
        response = self.apply()
        self.assertRedirects(response, self.list_url, fetch_redirect_response=False)
        application = BoothApplication.objects.get()
        self.assertEqual(application.vendor, self.vendor)
        self.assertEqual(application.booth_tier, self.tier)
        self.assertEqual(application.status, "PENDING")

    def test_duplicate_application_is_rejected(self):
        self.client.force_login(self.vendor)
        self.apply()
        response = self.apply("A different description here")
        self.assertRedirects(response, self.list_url, fetch_redirect_response=False)
        self.assertEqual(BoothApplication.objects.count(), 1)
        self.assertEqual(BoothApplication.objects.get().product_description,
                         "Hand-poured soy candles")

    def test_applying_beyond_capacity_is_allowed(self):
        other = User.objects.create_user("ven2", password="pw-12345-test", role="VENDOR")
        BoothApplication.objects.create(booth_tier=self.tier, vendor=other,
                                        product_description="Taken slot", status="APPROVED")
        self.client.force_login(self.vendor)
        self.apply()
        self.assertEqual(BoothApplication.objects.filter(booth_tier=self.tier).count(), 2)

    def test_unpublished_event_returns_404(self):
        draft = make_event(self.organizer, self.venue, title="Draft", slug="draft", status="DRAFT")
        tier = make_tier(draft)
        self.client.force_login(self.vendor)
        response = self.client.post(reverse("vendors:apply", args=[tier.pk]),
                                    {"product_description": "Hand-poured soy candles"})
        self.assertEqual(response.status_code, 404)

    def test_ended_event_is_refused(self):
        past = timezone.now() - timedelta(days=2)
        old = make_event(self.organizer, self.venue, title="Old", slug="old",
                         start_at=past, end_at=past + timedelta(hours=3))
        tier = make_tier(old)
        self.client.force_login(self.vendor)
        response = self.client.post(reverse("vendors:apply", args=[tier.pk]),
                                    {"product_description": "Hand-poured soy candles"})
        self.assertRedirects(response, reverse("events:detail", args=[old.slug]),
                             fetch_redirect_response=False)
        self.assertEqual(BoothApplication.objects.count(), 0)

    def test_my_applications_redirects_non_vendors(self):
        self.client.force_login(self.attendee)
        self.assertEqual(self.client.get(self.list_url).status_code, 302)


class WithdrawTests(ApplicationTestBase):
    def make_application(self, **overrides):
        fields = dict(booth_tier=self.tier, vendor=self.vendor,
                      product_description="Hand-poured soy candles")
        fields.update(overrides)
        return BoothApplication.objects.create(**fields)

    def test_withdraw_marks_withdrawn(self):
        application = self.make_application()
        self.client.force_login(self.vendor)
        self.client.post(reverse("vendors:withdraw", args=[application.pk]))
        application.refresh_from_db()
        self.assertEqual(application.status, "WITHDRAWN")

    def test_withdraw_requires_post(self):
        application = self.make_application()
        self.client.force_login(self.vendor)
        response = self.client.get(reverse("vendors:withdraw", args=[application.pk]))
        self.assertEqual(response.status_code, 405)

    def test_cannot_withdraw_someone_elses_application(self):
        application = self.make_application()
        other = User.objects.create_user("ven2", password="pw-12345-test", role="VENDOR")
        self.client.force_login(other)
        response = self.client.post(reverse("vendors:withdraw", args=[application.pk]))
        self.assertEqual(response.status_code, 404)
        application.refresh_from_db()
        self.assertEqual(application.status, "PENDING")

    def test_rejected_application_cannot_be_withdrawn(self):
        application = self.make_application(status="REJECTED")
        self.client.force_login(self.vendor)
        self.client.post(reverse("vendors:withdraw", args=[application.pk]))
        application.refresh_from_db()
        self.assertEqual(application.status, "REJECTED")

    def test_withdrawn_application_is_reopened_not_duplicated(self):
        application = self.make_application(status="WITHDRAWN", reviewed_at=timezone.now())
        self.client.force_login(self.vendor)
        self.apply("Updated candle and soap range")
        self.assertEqual(BoothApplication.objects.count(), 1)
        application.refresh_from_db()
        self.assertEqual(application.status, "PENDING")
        self.assertIsNone(application.reviewed_at)
        self.assertEqual(application.product_description, "Updated candle and soap range")

    def test_withdrawing_approved_application_frees_the_slot(self):
        application = self.make_application(status="APPROVED")
        self.client.force_login(self.vendor)
        self.client.post(reverse("vendors:withdraw", args=[application.pk]))
        response = self.client.get(reverse("events:detail", args=[self.event.slug]))
        self.assertEqual(response.context["booth_tiers"][0].remaining, 1)


class ApplicationPageTests(ApplicationTestBase):
    def make_application(self, **overrides):
        fields = dict(booth_tier=self.tier, vendor=self.vendor,
                      product_description="Hand-poured soy candles")
        fields.update(overrides)
        return BoothApplication.objects.create(**fields)

    def test_apply_form_shows_tier_and_business_name(self):
        self.client.force_login(self.vendor)
        response = self.client.get(self.apply_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.tier.name)
        self.assertContains(response, "Kiko Candles")

    def test_blank_business_name_blocks_application(self):
        self.vendor.profile.business_or_stage_name = ""
        self.vendor.profile.save()
        self.client.force_login(self.vendor)
        response = self.apply()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Add your business name")
        self.assertEqual(BoothApplication.objects.count(), 0)

    def test_short_description_shows_error(self):
        self.client.force_login(self.vendor)
        response = self.apply("too short")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "at least 10 characters")
        self.assertEqual(BoothApplication.objects.count(), 0)

    def test_my_applications_lists_only_own_rows(self):
        other = User.objects.create_user("ven2", password="pw-12345-test", role="VENDOR")
        self.make_application()
        self.make_application(vendor=other, product_description="Not mine at all")
        self.client.force_login(self.vendor)
        response = self.client.get(self.list_url)
        self.assertEqual([a.vendor for a in response.context["applications"]], [self.vendor])

    def test_my_applications_empty_state(self):
        self.client.force_login(self.vendor)
        self.assertContains(self.client.get(self.list_url), "No applications yet")

    def test_pending_row_has_withdraw_button(self):
        application = self.make_application()
        self.client.force_login(self.vendor)
        self.assertContains(self.client.get(self.list_url),
                            reverse("vendors:withdraw", args=[application.pk]))

    def test_withdrawn_row_offers_reapply(self):
        self.make_application(status="WITHDRAWN")
        self.client.force_login(self.vendor)
        self.assertContains(self.client.get(self.list_url), self.apply_url)


class DetailApplyButtonTests(ApplicationTestBase):
    def setUp(self):
        super().setUp()
        self.detail_url = reverse("events:detail", args=[self.event.slug])

    def test_vendor_sees_apply_button(self):
        self.client.force_login(self.vendor)
        self.assertContains(self.client.get(self.detail_url), self.apply_url)

    def test_anonymous_attendee_and_organizer_do_not(self):
        self.assertNotContains(self.client.get(self.detail_url), self.apply_url)
        for user in (self.attendee, self.organizer):
            self.client.force_login(user)
            self.assertNotContains(self.client.get(self.detail_url), self.apply_url)

    def test_applied_tier_shows_status_not_button(self):
        BoothApplication.objects.create(booth_tier=self.tier, vendor=self.vendor,
                                        product_description="Hand-poured soy candles")
        self.client.force_login(self.vendor)
        response = self.client.get(self.detail_url)
        self.assertContains(response, "Applied: PENDING")
        self.assertNotContains(response, self.apply_url)

    def test_withdrawn_tier_offers_reapply(self):
        BoothApplication.objects.create(booth_tier=self.tier, vendor=self.vendor,
                                        product_description="Hand-poured soy candles",
                                        status="WITHDRAWN")
        self.client.force_login(self.vendor)
        response = self.client.get(self.detail_url)
        self.assertContains(response, "Re-apply")
        self.assertContains(response, self.apply_url)

    def test_ended_event_hides_apply_button(self):
        past = timezone.now() - timedelta(days=2)
        old = make_event(self.organizer, self.venue, title="Old", slug="old",
                         start_at=past, end_at=past + timedelta(hours=3))
        tier = make_tier(old)
        self.client.force_login(self.vendor)
        response = self.client.get(reverse("events:detail", args=[old.slug]))
        self.assertNotContains(response, reverse("vendors:apply", args=[tier.pk]))

    def test_my_applications_nav_link_is_vendor_only(self):
        self.client.force_login(self.vendor)
        self.assertContains(self.client.get(reverse("home:home")), self.list_url)
        self.client.force_login(self.attendee)
        self.assertNotContains(self.client.get(reverse("home:home")), self.list_url)


class WaitlistedStatusTests(ApplicationTestBase):
    def make_waitlisted(self):
        return BoothApplication.objects.create(
            booth_tier=self.tier, vendor=self.vendor,
            product_description="Hand-poured soy candles", status="WAITLISTED",
        )

    def test_waitlisted_is_a_valid_status(self):
        application = BoothApplication(
            booth_tier=self.tier, vendor=self.vendor,
            product_description="Hand-poured soy candles", status="WAITLISTED",
        )
        application.full_clean()  # raises ValidationError if the choice is missing

    def test_waitlisted_application_can_be_withdrawn(self):
        application = self.make_waitlisted()
        self.client.force_login(self.vendor)
        self.client.post(reverse("vendors:withdraw", args=[application.pk]))
        application.refresh_from_db()
        self.assertEqual(application.status, "WITHDRAWN")

    def test_waitlisted_application_blocks_a_duplicate_apply(self):
        self.make_waitlisted()
        self.client.force_login(self.vendor)
        response = self.apply("A different description here")
        self.assertRedirects(response, self.list_url, fetch_redirect_response=False)
        self.assertEqual(BoothApplication.objects.count(), 1)

    def test_waitlisted_does_not_use_a_slot(self):
        self.make_waitlisted()
        response = self.client.get(reverse("events:detail", args=[self.event.slug]))
        self.assertEqual(response.context["booth_tiers"][0].remaining, 1)

    def test_waitlisted_shows_on_my_applications(self):
        self.make_waitlisted()
        self.client.force_login(self.vendor)
        response = self.client.get(self.list_url)
        self.assertContains(response, "Waitlisted")


class EventApplicationsPageTests(ApplicationTestBase):
    def setUp(self):
        super().setUp()
        self.url = reverse("vendors:event_applications", args=[self.event.slug])

    def make_application(self, **overrides):
        fields = dict(booth_tier=self.tier, vendor=self.vendor,
                      product_description="Hand-poured soy candles")
        fields.update(overrides)
        return BoothApplication.objects.create(**fields)

    def test_owner_sees_applications_with_business_name(self):
        self.make_application()
        self.client.force_login(self.organizer)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Kiko Candles")
        self.assertContains(response, "Hand-poured soy candles")

    def test_other_organizer_gets_404(self):
        other = User.objects.create_user("org2", password="pw-12345-test", role="ORGANIZER")
        self.client.force_login(other)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_vendor_and_attendee_are_redirected(self):
        for user in (self.vendor, self.attendee):
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_anonymous_goes_to_login(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.url)

    def test_other_events_applications_are_not_listed(self):
        other_event = make_event(self.organizer, self.venue, title="Other", slug="other")
        other_tier = make_tier(other_event, name="Other tier")
        rival = User.objects.create_user("rival", password="pw-12345-test", role="VENDOR")
        BoothApplication.objects.create(booth_tier=other_tier, vendor=rival,
                                        product_description="Not for this event")
        self.client.force_login(self.organizer)
        self.assertNotContains(self.client.get(self.url), "Not for this event")

    def test_tier_shows_approved_count(self):
        self.make_application(status="APPROVED")
        waitlisted = User.objects.create_user("ven2", password="pw-12345-test", role="VENDOR")
        self.make_application(vendor=waitlisted, status="WAITLISTED")
        self.client.force_login(self.organizer)
        response = self.client.get(self.url)
        self.assertEqual(response.context["tiers"][0].approved, 1)
        self.assertContains(response, "Waitlisted")

    def test_withdrawn_application_is_still_listed(self):
        self.make_application(status="WITHDRAWN")
        self.client.force_login(self.organizer)
        self.assertContains(self.client.get(self.url), "Withdrawn")

    def test_empty_states(self):
        self.client.force_login(self.organizer)
        self.assertContains(self.client.get(self.url), "No applications for this tier yet")
        empty = make_event(self.organizer, self.venue, title="Empty", slug="empty")
        response = self.client.get(reverse("vendors:event_applications", args=[empty.slug]))
        self.assertContains(response, "No booth tiers yet")

    def test_query_count_does_not_grow_with_applications(self):
        self.client.force_login(self.organizer)
        for i in range(3):
            vendor = User.objects.create_user(f"v{i}", password="pw-12345-test", role="VENDOR")
            self.make_application(vendor=vendor)
        with self.assertNumQueries(6):  # session, user, event, tiers, applications
            self.client.get(self.url)

    def test_event_page_links_to_applications_for_owner_only(self):
        detail = reverse("events:detail", args=[self.event.slug])
        self.client.force_login(self.organizer)
        self.assertContains(self.client.get(detail), self.url)
        self.client.force_login(self.vendor)
        self.assertNotContains(self.client.get(detail), self.url)


class ApplicationReviewFormTests(SimpleTestCase):
    def test_valid_decisions(self):
        for decision in ("APPROVED", "WAITLISTED", "REJECTED"):
            self.assertTrue(ApplicationReviewForm({"decision": decision}).is_valid())

    def test_withdrawn_and_unknown_decisions_are_invalid(self):
        for decision in ("WITHDRAWN", "PENDING", "NOPE", ""):
            self.assertFalse(ApplicationReviewForm({"decision": decision}).is_valid())

    def test_notes_are_optional_and_stripped(self):
        form = ApplicationReviewForm({"decision": "APPROVED", "organizer_notes": "  Bring your own table  "})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["organizer_notes"], "Bring your own table")


class ReviewApplicationTests(ApplicationTestBase):
    def setUp(self):
        super().setUp()
        self.application = BoothApplication.objects.create(
            booth_tier=self.tier, vendor=self.vendor,
            product_description="Hand-poured soy candles",
        )
        self.review_url = reverse("vendors:review", args=[self.application.pk])
        self.page_url = reverse("vendors:event_applications", args=[self.event.slug])

    def rival(self, name="rival", **overrides):
        vendor = User.objects.create_user(name, password="pw-12345-test", role="VENDOR")
        fields = dict(booth_tier=self.tier, vendor=vendor, product_description="Rival product range")
        fields.update(overrides)
        return BoothApplication.objects.create(**fields)

    def review(self, decision, notes="", url=None):
        return self.client.post(url or self.review_url,
                                {"decision": decision, "organizer_notes": notes})

    def refresh(self):
        self.application.refresh_from_db()
        return self.application

    def test_approve_sets_status_notes_and_reviewed_at(self):
        self.client.force_login(self.organizer)
        response = self.review("APPROVED", "Bring your own table")
        self.assertRedirects(response, self.page_url, fetch_redirect_response=False)
        application = self.refresh()
        self.assertEqual(application.status, "APPROVED")
        self.assertEqual(application.organizer_notes, "Bring your own table")
        self.assertIsNotNone(application.reviewed_at)

    def test_waitlist_and_reject(self):
        self.client.force_login(self.organizer)
        self.review("WAITLISTED")
        self.assertEqual(self.refresh().status, "WAITLISTED")
        self.review("REJECTED", "Not a fit this time")
        self.assertEqual(self.refresh().status, "REJECTED")

    def test_vendor_sees_the_organizers_note(self):
        self.client.force_login(self.organizer)
        self.review("REJECTED", "Not a fit this time")
        self.client.force_login(self.vendor)
        response = self.client.get(self.list_url)
        self.assertContains(response, "Not a fit this time")
        self.assertContains(response, "Rejected")

    def test_approve_beyond_capacity_is_refused(self):
        self.rival(status="APPROVED")  # tier has 1 slot and it is taken
        self.client.force_login(self.organizer)
        response = self.review("APPROVED")
        self.assertEqual(self.refresh().status, "PENDING")
        self.assertEqual(response.status_code, 302)
        page = self.client.get(self.page_url)
        self.assertContains(page, "slot(s) for Dry goods are taken")

    def test_waitlist_is_allowed_when_full(self):
        self.rival(status="APPROVED")
        self.client.force_login(self.organizer)
        self.review("WAITLISTED")
        self.assertEqual(self.refresh().status, "WAITLISTED")

    def test_reapproving_the_same_application_does_not_count_itself(self):
        self.application.status = "APPROVED"
        self.application.save()
        self.client.force_login(self.organizer)
        self.review("APPROVED", "Updated note")
        application = self.refresh()
        self.assertEqual(application.status, "APPROVED")
        self.assertEqual(application.organizer_notes, "Updated note")

    def test_rejecting_an_approved_vendor_frees_the_slot(self):
        self.application.status = "APPROVED"
        self.application.save()
        other = self.rival(status="WAITLISTED")
        self.client.force_login(self.organizer)
        self.review("REJECTED")
        self.review("APPROVED", url=reverse("vendors:review", args=[other.pk]))
        other.refresh_from_db()
        self.assertEqual(other.status, "APPROVED")

    def test_waitlisted_can_be_promoted_when_a_slot_is_free(self):
        self.application.status = "WAITLISTED"
        self.application.save()
        self.client.force_login(self.organizer)
        self.review("APPROVED")
        self.assertEqual(self.refresh().status, "APPROVED")

    def test_withdrawn_application_cannot_be_reviewed(self):
        self.application.status = "WITHDRAWN"
        self.application.save()
        self.client.force_login(self.organizer)
        self.review("APPROVED")
        self.assertEqual(self.refresh().status, "WITHDRAWN")

    def test_invalid_decision_changes_nothing(self):
        self.client.force_login(self.organizer)
        self.review("WITHDRAWN")
        self.assertEqual(self.refresh().status, "PENDING")
        self.assertIsNone(self.refresh().reviewed_at)

    def test_cancelled_event_blocks_review(self):
        self.event.status = "CANCELLED"
        self.event.save()
        self.client.force_login(self.organizer)
        self.review("APPROVED")
        self.assertEqual(self.refresh().status, "PENDING")

    def test_other_organizer_gets_404(self):
        other = User.objects.create_user("org2", password="pw-12345-test", role="ORGANIZER")
        self.client.force_login(other)
        self.assertEqual(self.review("APPROVED").status_code, 404)
        self.assertEqual(self.refresh().status, "PENDING")

    def test_vendor_and_attendee_cannot_review(self):
        for user in (self.vendor, self.attendee):
            self.client.force_login(user)
            self.assertEqual(self.review("APPROVED").status_code, 302)
        self.assertEqual(self.refresh().status, "PENDING")

    def test_anonymous_goes_to_login(self):
        response = self.review("APPROVED")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.url)
        self.assertEqual(self.refresh().status, "PENDING")

    def test_review_requires_post(self):
        self.client.force_login(self.organizer)
        self.assertEqual(self.client.get(self.review_url).status_code, 405)

    def test_page_shows_review_buttons_except_for_withdrawn(self):
        withdrawn = self.rival(status="WITHDRAWN")
        self.client.force_login(self.organizer)
        response = self.client.get(self.page_url)
        self.assertContains(response, self.review_url)
        self.assertNotContains(response, reverse("vendors:review", args=[withdrawn.pk]))
        self.assertContains(response, "Withdrawn by vendor")


class ComplianceWarningTests(ApplicationTestBase):
    def setUp(self):
        super().setUp()
        self.health = PermitType.objects.create(
            code="HEALTH_W", name="Health card", issuing_office="City Health",
            scope="VENDOR", trigger_rule="ALWAYS", description="",
        )
        BoothTierRequirement.objects.create(booth_tier=self.tier, permit_type=self.health)
        self.page_url = reverse("vendors:event_applications", args=[self.event.slug])
        self.detail_url = reverse("events:detail", args=[self.event.slug])

    def verified_document(self, vendor=None, **overrides):
        fields = dict(
            vendor=vendor or self.vendor, permit_type=self.health, reference_no="HC-1",
            document="permits/vendors/x.pdf", status="VERIFIED",
            expires_on=timezone.localdate() + timedelta(days=365),
        )
        fields.update(overrides)
        return VendorCompliance.objects.create(**fields)

    def make_application(self, vendor=None, **overrides):
        fields = dict(booth_tier=self.tier, vendor=vendor or self.vendor,
                      product_description="Hand-poured soy candles")
        fields.update(overrides)
        return BoothApplication.objects.create(**fields)

    def extra_vendor(self, name):
        return User.objects.create_user(name, password="pw-12345-test", role="VENDOR")

    # --- vendor's apply page
    def test_apply_page_warns_about_missing_documents(self):
        self.client.force_login(self.vendor)
        response = self.client.get(self.apply_url)
        self.assertContains(response, "asks for documents")
        self.assertContains(response, "Health card: Not uploaded")
        self.assertContains(response, reverse("permits:my_documents"))

    def test_apply_page_has_no_warning_when_documents_are_verified(self):
        self.verified_document()
        self.client.force_login(self.vendor)
        self.assertNotContains(self.client.get(self.apply_url), "asks for documents")

    def test_apply_page_has_no_warning_when_tier_requires_nothing(self):
        BoothTierRequirement.objects.all().delete()
        self.client.force_login(self.vendor)
        self.assertNotContains(self.client.get(self.apply_url), "asks for documents")

    def test_missing_documents_do_not_block_applying(self):
        self.client.force_login(self.vendor)
        response = self.apply()
        self.assertRedirects(response, self.list_url, fetch_redirect_response=False)
        self.assertEqual(BoothApplication.objects.count(), 1)

    # --- organizer's applications page
    def test_organizer_sees_missing_documents(self):
        self.make_application()
        self.client.force_login(self.organizer)
        response = self.client.get(self.page_url)
        self.assertContains(response, "Missing documents")
        self.assertContains(response, "Health card: Not uploaded")
        self.assertContains(response, "Requires: Health card")

    def test_organizer_sees_documents_verified(self):
        self.verified_document()
        self.make_application()
        self.client.force_login(self.organizer)
        response = self.client.get(self.page_url)
        self.assertContains(response, "Documents verified")
        self.assertNotContains(response, "Missing documents")

    def test_pending_document_is_shown_as_awaiting_verification(self):
        self.verified_document(status="PENDING")
        self.make_application()
        self.client.force_login(self.organizer)
        self.assertContains(self.client.get(self.page_url), "Health card: Awaiting verification")

    def test_no_compliance_note_for_withdrawn_or_rejected(self):
        self.make_application(status="WITHDRAWN")
        self.make_application(vendor=self.extra_vendor("ven2"), status="REJECTED")
        self.client.force_login(self.organizer)
        response = self.client.get(self.page_url)
        self.assertNotContains(response, "Missing documents")
        self.assertNotContains(response, "Documents verified")

    def test_no_compliance_note_when_tier_requires_nothing(self):
        BoothTierRequirement.objects.all().delete()
        self.make_application()
        self.client.force_login(self.organizer)
        response = self.client.get(self.page_url)
        self.assertNotContains(response, "Missing documents")
        self.assertNotContains(response, "Documents verified")

    def test_organizer_can_still_approve_with_missing_documents(self):
        application = self.make_application()
        self.client.force_login(self.organizer)
        self.client.post(reverse("vendors:review", args=[application.pk]),
                         {"decision": "APPROVED", "organizer_notes": ""})
        application.refresh_from_db()
        self.assertEqual(application.status, "APPROVED")

    def test_attach_sets_gaps_per_application(self):
        covered = self.make_application()
        self.verified_document()
        lacking = self.make_application(vendor=self.extra_vendor("ven2"))
        tiers = list(tiers_with_applications(self.event))
        attach_compliance_gaps(tiers, self.event)
        by_pk = {a.pk: a for a in tiers[0].applications.all()}
        self.assertEqual(by_pk[covered.pk].compliance_gaps, [])
        self.assertEqual([g.permit_type for g in by_pk[lacking.pk].compliance_gaps], [self.health])

    def test_query_count_stays_fixed_with_requirements_and_many_applications(self):
        self.client.force_login(self.organizer)
        for i in range(4):
            vendor = self.extra_vendor(f"v{i}")
            self.make_application(vendor=vendor)
            if i % 2:
                self.verified_document(vendor=vendor)
        # session, user, event, tiers, applications, requirements, vendors' documents
        with self.assertNumQueries(7):
            self.client.get(self.page_url)

    # --- event page
    def test_event_page_lists_required_documents(self):
        self.assertContains(self.client.get(self.detail_url), "Requires: Health card")


class RemainingSlotsTests(EventTestBase):
    def setUp(self):
        self.event = make_event(self.organizer, self.venue)
        self.tier = make_tier(self.event, slots_total=2)
        self.directory_url = reverse("vendors:booth_directory")

    def apply_as(self, name, status):
        vendor = User.objects.create_user(name, password="pw-12345-test", role="VENDOR")
        return BoothApplication.objects.create(
            booth_tier=self.tier, vendor=vendor,
            product_description="Hand-poured soy candles", status=status,
        )

    def directory_row(self):
        return list(self.client.get(self.directory_url).context["tiers"])[0]

    def test_only_approved_applications_use_a_slot(self):
        for i, status in enumerate(("APPROVED", "PENDING", "WAITLISTED", "REJECTED", "WITHDRAWN")):
            self.apply_as(f"v{i}", status)
        row = self.directory_row()
        self.assertEqual(row.approved, 1)
        self.assertEqual(row.remaining, 1)

    def test_directory_shows_remaining_of_total(self):
        self.apply_as("v1", "APPROVED")
        self.assertContains(self.client.get(self.directory_url), "1 of 2")

    def test_full_tier_shows_full(self):
        self.apply_as("v1", "APPROVED")
        self.apply_as("v2", "APPROVED")
        response = self.client.get(self.directory_url)
        self.assertContains(response, "Full")
        self.assertNotContains(response, "0 of 2")

    def test_tier_with_no_applications_shows_all_slots(self):
        self.assertContains(self.client.get(self.directory_url), "2 of 2")

    def test_directory_is_still_a_single_query(self):
        self.apply_as("v1", "APPROVED")
        with self.assertNumQueries(1):
            rows = list(open_booth_tiers())
            self.assertEqual(rows[0].remaining, 1)
            self.assertEqual(rows[0].event.venue.district.name, "Cebu City")

    def test_event_page_and_directory_agree(self):
        self.apply_as("v1", "APPROVED")
        detail = self.client.get(reverse("events:detail", args=[self.event.slug]))
        self.assertEqual(detail.context["booth_tiers"][0].remaining, self.directory_row().remaining)


class RoleGuardMatrixTests(EventTestBase):
    """Every protected vendors URL against every role, in one table."""

    def setUp(self):
        self.event = make_event(self.organizer, self.venue)
        self.tier = make_tier(self.event)
        self.vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")
        self.performer = User.objects.create_user("perf", password="pw-12345-test", role="PERFORMER")
        self.application = BoothApplication.objects.create(
            booth_tier=self.tier, vendor=self.vendor,
            product_description="Hand-poured soy candles",
        )
        self.users = {
            "ORGANIZER": self.organizer, "VENDOR": self.vendor,
            "ATTENDEE": self.attendee, "PERFORMER": self.performer,
        }
        self.events_list = reverse("events:list")

    def endpoints(self):
        """(name, method, url, the one role allowed in)"""
        return [
            ("tier_create", "get", reverse("vendors:tier_create", args=[self.event.slug]), "ORGANIZER"),
            ("tier_edit", "get", reverse("vendors:tier_edit", args=[self.tier.pk]), "ORGANIZER"),
            ("tier_delete", "post", reverse("vendors:tier_delete", args=[self.tier.pk]), "ORGANIZER"),
            ("needs_vendors", "get", reverse("vendors:needs_vendors"), "ORGANIZER"),
            ("event_applications", "get", reverse("vendors:event_applications", args=[self.event.slug]), "ORGANIZER"),
            ("review", "post", reverse("vendors:review", args=[self.application.pk]), "ORGANIZER"),
            ("apply", "get", reverse("vendors:apply", args=[self.tier.pk]), "VENDOR"),
            ("my_applications", "get", reverse("vendors:my_applications"), "VENDOR"),
            ("withdraw", "post", reverse("vendors:withdraw", args=[self.application.pk]), "VENDOR"),
        ]

    def call(self, method, url):
        return getattr(self.client, method)(url)

    def test_anonymous_is_sent_to_login_everywhere(self):
        for name, method, url, _role in self.endpoints():
            with self.subTest(endpoint=name):
                response = self.call(method, url)
                self.assertEqual(response.status_code, 302)
                self.assertTrue(response.url.startswith(reverse("login:login")))

    def test_wrong_roles_are_bounced_to_the_events_list_and_change_nothing(self):
        for name, method, url, allowed in self.endpoints():
            for role, user in self.users.items():
                if role == allowed:
                    continue
                with self.subTest(endpoint=name, role=role):
                    self.client.force_login(user)
                    response = self.call(method, url)
                    self.assertEqual(response.status_code, 302)
                    self.assertEqual(response.url, self.events_list)
        self.assertTrue(BoothTier.objects.filter(pk=self.tier.pk).exists())
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, "PENDING")

    def test_the_right_role_is_not_bounced(self):
        # withdraw runs last because it changes the application
        for name, method, url, allowed in self.endpoints():
            with self.subTest(endpoint=name):
                self.client.force_login(self.users[allowed])
                response = self.call(method, url)
                self.assertIn(response.status_code, (200, 302))
                if response.status_code == 302:
                    self.assertNotEqual(response.url, self.events_list)


class DuplicateApplicationRuleTests(EventTestBase):
    def test_database_rejects_a_second_application_for_the_same_tier(self):
        event = make_event(self.organizer, self.venue)
        tier = make_tier(event)
        vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")
        BoothApplication.objects.create(booth_tier=tier, vendor=vendor, product_description="First one here")
        with self.assertRaises(IntegrityError), transaction.atomic():
            BoothApplication.objects.create(booth_tier=tier, vendor=vendor, product_description="Second one here")
        self.assertEqual(BoothApplication.objects.count(), 1)


class CapacityAfterWithdrawTests(ApplicationTestBase):
    def test_withdrawing_an_approved_vendor_lets_a_waitlisted_one_in(self):
        approved = BoothApplication.objects.create(
            booth_tier=self.tier, vendor=self.vendor,
            product_description="Hand-poured soy candles", status="APPROVED",
        )
        other = User.objects.create_user("ven2", password="pw-12345-test", role="VENDOR")
        waitlisted = BoothApplication.objects.create(
            booth_tier=self.tier, vendor=other,
            product_description="Soaps and scrubs", status="WAITLISTED",
        )
        review_url = reverse("vendors:review", args=[waitlisted.pk])

        self.client.force_login(self.organizer)  # tier has one slot and it is taken
        self.client.post(review_url, {"decision": "APPROVED", "organizer_notes": ""})
        waitlisted.refresh_from_db()
        self.assertEqual(waitlisted.status, "WAITLISTED")

        self.client.force_login(self.vendor)
        self.client.post(reverse("vendors:withdraw", args=[approved.pk]))

        self.client.force_login(self.organizer)
        self.client.post(review_url, {"decision": "APPROVED", "organizer_notes": ""})
        waitlisted.refresh_from_db()
        self.assertEqual(waitlisted.status, "APPROVED")


class TierSlotsGuardTests(EventTestBase):
    def setUp(self):
        self.event = make_event(self.organizer, self.venue)
        self.tier = make_tier(self.event, slots_total=3)
        for i, status in enumerate(("APPROVED", "APPROVED", "PENDING", "WAITLISTED")):
            vendor = User.objects.create_user(f"v{i}", password="pw-12345-test", role="VENDOR")
            BoothApplication.objects.create(booth_tier=self.tier, vendor=vendor,
                                            product_description="Product range", status=status)

    def form(self, slots):
        data = {"name": "Dry goods", "booth_category": "DRY_GOODS", "max_width_m": "2",
                "max_depth_m": "2", "power_watts": 0, "fee": "500", "slots_total": slots,
                "guidelines": ""}
        return BoothTierForm(data, instance=self.tier)

    def test_cannot_offer_fewer_slots_than_approved_vendors(self):
        form = self.form(1)
        self.assertFalse(form.is_valid())
        self.assertIn("2 vendor(s) are already approved", form.errors["slots_total"][0])

    def test_can_reduce_to_exactly_the_approved_count(self):
        self.assertTrue(self.form(2).is_valid())

    def test_can_increase_slots(self):
        self.assertTrue(self.form(10).is_valid())

    def test_pending_and_waitlisted_do_not_hold_slots_back(self):
        # 2 approved + 1 pending + 1 waitlisted: going down to 2 is allowed
        self.assertTrue(self.form(2).is_valid())


class VendorsAdminTests(EventTestBase):
    def setUp(self):
        self.admin_user = User.objects.create_superuser("boss", "boss@example.com", "pw-12345-test")
        self.event = make_event(self.organizer, self.venue)
        self.tier = make_tier(self.event, name="Hot food")
        self.vendor = User.objects.create_user("kiko", password="pw-12345-test", role="VENDOR")
        other = User.objects.create_user("ana", password="pw-12345-test", role="VENDOR")
        BoothApplication.objects.create(booth_tier=self.tier, vendor=self.vendor,
                                        product_description="Candles", status="WAITLISTED")
        BoothApplication.objects.create(booth_tier=self.tier, vendor=other,
                                        product_description="Soaps", status="PENDING")
        self.client.force_login(self.admin_user)

    def test_changelists_render(self):
        for name in ("admin:vendors_boothtier_changelist", "admin:vendors_boothapplication_changelist"):
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_applications_are_searchable_by_vendor_username(self):
        response = self.client.get(reverse("admin:vendors_boothapplication_changelist"), {"q": "kiko"})
        self.assertContains(response, "kiko")
        self.assertNotContains(response, "ana -&gt;")

    def test_applications_can_be_filtered_by_waitlisted_status(self):
        response = self.client.get(reverse("admin:vendors_boothapplication_changelist"),
                                   {"status__exact": "WAITLISTED"})
        self.assertContains(response, "kiko")
        self.assertNotContains(response, "ana -&gt;")




class BoothReapplyNotesTests(ApplicationTestBase):
    def test_reapplying_after_withdrawing_clears_the_old_organizer_note(self):
        BoothApplication.objects.create(
            booth_tier=self.tier, vendor=self.vendor, product_description="Hand-poured soy candles",
            status="WITHDRAWN", organizer_notes="Old note", reviewed_at=timezone.now(),
        )
        self.client.force_login(self.vendor)
        self.apply("A brand new product range")
        application = BoothApplication.objects.get()
        self.assertEqual(application.status, "PENDING")
        self.assertEqual(application.organizer_notes, "")
        self.assertIsNone(application.reviewed_at)