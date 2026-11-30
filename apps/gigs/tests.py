from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import SimpleTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.core.capacity import FULL, REVIEWED, review_with_capacity
from apps.events.tests import EventTestBase, make_event

from .constants import (
    ACTIVE_APPLICATION_STATUSES, APPLICATION_APPROVED, APPLICATION_PENDING,
    APPLICATION_REJECTED, APPLICATION_WAITLISTED, APPLICATION_WITHDRAWN,
)
from .forms import GigApplicationForm, GigRoleForm
from .models import GigApplication, GigRole
from .rules import is_accepting_applications
from .selectors import open_gig_roles

User = get_user_model()

DT = "%Y-%m-%dT%H:%M"


class GigRoleFormTests(EventTestBase):
    def setUp(self):
        self.event = make_event(self.organizer, self.venue)
        self.first_day = timezone.localtime(self.event.start_at).date()

    def data(self, **overrides):
        call_time = timezone.localtime(self.event.start_at - timedelta(hours=1)).strftime(DT)
        data = {
            "title": "Acoustic set", "role_type": "ENTERTAINMENT", "description": "Two 30-minute sets",
            "slots_total": 2, "pay_amount": "1500", "call_time": call_time,
            "apply_by": self.first_day.isoformat(), "is_open": "on",
        }
        data.update(overrides)
        return data

    def form(self, instance=None, **overrides):
        return GigRoleForm(self.data(**overrides), event=self.event, instance=instance)

    def make_role(self, **overrides):
        fields = dict(event=self.event, title="Acoustic set", role_type="ENTERTAINMENT", slots_total=3)
        fields.update(overrides)
        return GigRole.objects.create(**fields)

    def test_valid_form(self):
        self.assertTrue(self.form().is_valid(), self.form().errors)

    def test_pay_call_time_and_deadline_are_optional(self):
        form = self.form(pay_amount="", call_time="", apply_by="", is_open="")
        self.assertTrue(form.is_valid(), form.errors)

    def test_zero_slots_is_rejected(self):
        form = self.form(slots_total=0)
        self.assertFalse(form.is_valid())
        self.assertIn("at least one slot", form.errors["slots_total"][0])

    def test_negative_pay_is_rejected(self):
        form = self.form(pay_amount="-5")
        self.assertFalse(form.is_valid())
        self.assertIn("negative", form.errors["pay_amount"][0])

    def test_call_time_after_the_event_ends_is_rejected(self):
        late = timezone.localtime(self.event.end_at + timedelta(hours=1)).strftime(DT)
        form = self.form(call_time=late)
        self.assertFalse(form.is_valid())
        self.assertIn("before the event ends", form.errors["call_time"][0])

    def test_call_time_before_the_event_starts_is_allowed(self):
        early = timezone.localtime(self.event.start_at - timedelta(hours=5)).strftime(DT)
        self.assertTrue(self.form(call_time=early).is_valid())

    def test_deadline_after_the_first_event_day_is_rejected(self):
        form = self.form(apply_by=(self.first_day + timedelta(days=1)).isoformat())
        self.assertFalse(form.is_valid())
        self.assertIn("first day of the event", form.errors["apply_by"][0])

    def test_deadline_on_the_first_event_day_is_allowed(self):
        self.assertTrue(self.form(apply_by=self.first_day.isoformat()).is_valid())

    def test_new_deadline_in_the_past_is_rejected(self):
        yesterday = timezone.localdate() - timedelta(days=1)
        form = self.form(apply_by=yesterday.isoformat())
        self.assertFalse(form.is_valid())
        self.assertIn("in the past", form.errors["apply_by"][0])

    def test_an_old_unchanged_deadline_does_not_block_editing(self):
        yesterday = timezone.localdate() - timedelta(days=1)
        role = self.make_role(apply_by=yesterday)
        form = self.form(instance=role, apply_by=yesterday.isoformat(), pay_amount="2000")
        self.assertTrue(form.is_valid(), form.errors)

    def test_cannot_offer_fewer_slots_than_approved_performers(self):
        role = self.make_role(slots_total=3)
        for i, status in enumerate(("APPROVED", "APPROVED", "PENDING", "WAITLISTED")):
            performer = User.objects.create_user(f"p{i}", password="pw-12345-test", role="PERFORMER")
            GigApplication.objects.create(gig_role=role, applicant=performer, status=status)
        too_few = self.form(instance=role, slots_total=1)
        self.assertFalse(too_few.is_valid())
        self.assertIn("2 performer(s) are already approved", too_few.errors["slots_total"][0])
        # exactly the approved count is fine; pending and waitlisted do not hold slots back
        self.assertTrue(self.form(instance=role, slots_total=2).is_valid())


class AcceptingApplicationsRuleTests(SimpleTestCase):
    def role(self, **fields):
        return GigRole(is_open=fields.pop("is_open", True), **fields)

    def test_open_role_without_a_deadline_accepts(self):
        self.assertTrue(is_accepting_applications(self.role()))

    def test_closed_role_never_accepts(self):
        self.assertFalse(is_accepting_applications(self.role(is_open=False)))
        self.assertFalse(is_accepting_applications(self.role(is_open=False, apply_by=date(2099, 1, 1))))

    def test_deadline_is_inclusive(self):
        today = date(2026, 12, 5)
        self.assertTrue(is_accepting_applications(self.role(apply_by=today), today=today))
        self.assertTrue(is_accepting_applications(self.role(apply_by=date(2026, 12, 6)), today=today))
        self.assertFalse(is_accepting_applications(self.role(apply_by=date(2026, 12, 4)), today=today))

    def test_defaults_to_todays_local_date(self):
        yesterday = timezone.localdate() - timedelta(days=1)
        tomorrow = timezone.localdate() + timedelta(days=1)
        self.assertFalse(is_accepting_applications(self.role(apply_by=yesterday)))
        self.assertTrue(is_accepting_applications(self.role(apply_by=tomorrow)))

class GigRoleViewTests(EventTestBase):
    def setUp(self):
        self.event = make_event(self.organizer, self.venue)
        self.first_day = timezone.localtime(self.event.start_at).date()
        self.create_url = reverse("gigs:role_create", args=[self.event.slug])
        self.detail_url = reverse("events:detail", args=[self.event.slug])

    def payload(self, **overrides):
        data = {
            "title": "Acoustic set", "role_type": "ENTERTAINMENT", "description": "Two 30-minute sets",
            "slots_total": 2, "pay_amount": "1500",
            "call_time": timezone.localtime(self.event.start_at - timedelta(hours=1)).strftime(DT),
            "apply_by": self.first_day.isoformat(), "is_open": "on",
        }
        data.update(overrides)
        return data

    def make_role(self, **overrides):
        fields = dict(event=self.event, title="Photographer", role_type="MEDIA", slots_total=2)
        fields.update(overrides)
        return GigRole.objects.create(**fields)

    def performer(self, name):
        return User.objects.create_user(name, password="pw-12345-test", role="PERFORMER")

    # --- create
    def test_owner_can_create_a_role(self):
        self.client.force_login(self.organizer)
        response = self.client.post(self.create_url, self.payload())
        self.assertRedirects(response, self.detail_url, fetch_redirect_response=False)
        role = GigRole.objects.get()
        self.assertEqual(role.event, self.event)
        self.assertEqual(role.title, "Acoustic set")
        self.assertEqual(role.slots_total, 2)
        self.assertTrue(role.is_open)

    def test_create_form_renders(self):
        self.client.force_login(self.organizer)
        response = self.client.get(self.create_url)
        self.assertContains(response, "Add a gig role")
        self.assertContains(response, self.event.title)

    def test_invalid_role_is_not_saved(self):
        self.client.force_login(self.organizer)
        response = self.client.post(self.create_url, self.payload(slots_total=0))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "at least one slot")
        self.assertEqual(GigRole.objects.count(), 0)

    def test_other_organizer_gets_404(self):
        other = User.objects.create_user("org2", password="pw-12345-test", role="ORGANIZER")
        self.client.force_login(other)
        self.assertEqual(self.client.get(self.create_url).status_code, 404)
        self.assertEqual(self.client.post(self.create_url, self.payload()).status_code, 404)
        self.assertEqual(GigRole.objects.count(), 0)

    def test_cannot_add_a_role_to_a_cancelled_event(self):
        self.event.status = "CANCELLED"
        self.event.save()
        self.client.force_login(self.organizer)
        response = self.client.post(self.create_url, self.payload())
        self.assertRedirects(response, self.detail_url, fetch_redirect_response=False)
        self.assertEqual(GigRole.objects.count(), 0)

    # --- edit
    def test_owner_can_edit_a_role(self):
        role = self.make_role()
        self.client.force_login(self.organizer)
        url = reverse("gigs:role_edit", args=[role.pk])
        self.assertContains(self.client.get(url), "Photographer")
        response = self.client.post(url, self.payload(title="Lead photographer", role_type="MEDIA"))
        self.assertRedirects(response, self.detail_url, fetch_redirect_response=False)
        role.refresh_from_db()
        self.assertEqual(role.title, "Lead photographer")

    def test_non_owner_cannot_edit(self):
        role = self.make_role()
        other = User.objects.create_user("org2", password="pw-12345-test", role="ORGANIZER")
        self.client.force_login(other)
        url = reverse("gigs:role_edit", args=[role.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url, self.payload(title="Hijacked")).status_code, 404)
        role.refresh_from_db()
        self.assertEqual(role.title, "Photographer")

    def test_edit_cannot_drop_slots_below_approved_performers(self):
        role = self.make_role(slots_total=3)
        for i in range(2):
            GigApplication.objects.create(gig_role=role, applicant=self.performer(f"p{i}"), status="APPROVED")
        self.client.force_login(self.organizer)
        response = self.client.post(reverse("gigs:role_edit", args=[role.pk]), self.payload(slots_total=1))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "2 performer(s) are already approved")
        role.refresh_from_db()
        self.assertEqual(role.slots_total, 3)

    # --- delete
    def test_role_without_applications_can_be_deleted(self):
        role = self.make_role()
        self.client.force_login(self.organizer)
        response = self.client.post(reverse("gigs:role_delete", args=[role.pk]))
        self.assertRedirects(response, self.detail_url, fetch_redirect_response=False)
        self.assertFalse(GigRole.objects.filter(pk=role.pk).exists())

    def test_role_with_applications_cannot_be_deleted(self):
        role = self.make_role()
        GigApplication.objects.create(gig_role=role, applicant=self.performer("p1"))
        self.client.force_login(self.organizer)
        self.client.post(reverse("gigs:role_delete", args=[role.pk]))
        self.assertTrue(GigRole.objects.filter(pk=role.pk).exists())
        page = self.client.get(self.detail_url)
        self.assertContains(page, "has applications")

    def test_delete_requires_post_and_ownership(self):
        role = self.make_role()
        url = reverse("gigs:role_delete", args=[role.pk])
        self.client.force_login(self.organizer)
        self.assertEqual(self.client.get(url).status_code, 405)
        other = User.objects.create_user("org2", password="pw-12345-test", role="ORGANIZER")
        self.client.force_login(other)
        self.assertEqual(self.client.post(url).status_code, 404)
        self.assertTrue(GigRole.objects.filter(pk=role.pk).exists())


class GigsCardOnEventPageTests(EventTestBase):
    def setUp(self):
        self.event = make_event(self.organizer, self.venue)
        self.detail_url = reverse("events:detail", args=[self.event.slug])

    def make_role(self, **overrides):
        fields = dict(event=self.event, title="Acoustic set", role_type="ENTERTAINMENT", slots_total=2)
        fields.update(overrides)
        return GigRole.objects.create(**fields)

    def test_empty_state(self):
        self.assertContains(self.client.get(self.detail_url), "No gigs are listed for this event yet")

    def test_public_sees_role_details(self):
        self.make_role(pay_amount=1500, apply_by=timezone.localdate() + timedelta(days=1))
        response = self.client.get(self.detail_url)
        self.assertContains(response, "Acoustic set")
        self.assertContains(response, "Live entertainment")
        self.assertContains(response, "PHP 1500")
        self.assertContains(response, "2 of 2 slots left")
        self.assertContains(response, "Open for applications until")

    def test_pay_to_be_agreed_when_blank(self):
        self.make_role()
        self.assertContains(self.client.get(self.detail_url), "Pay to be agreed")

    def test_closed_flag_shows_closed(self):
        self.make_role(is_open=False)
        self.assertContains(self.client.get(self.detail_url), "Applications closed")

    def test_passed_deadline_shows_closed(self):
        self.make_role(apply_by=timezone.localdate() - timedelta(days=1))
        self.assertContains(self.client.get(self.detail_url), "Applications closed")

    def test_full_role_shows_full(self):
        role = self.make_role(slots_total=1)
        performer = User.objects.create_user("p1", password="pw-12345-test", role="PERFORMER")
        GigApplication.objects.create(gig_role=role, applicant=performer, status="APPROVED")
        response = self.client.get(self.detail_url)
        self.assertContains(response, "Full")
        self.assertNotContains(response, "0 of 1")

    def test_only_this_events_roles_are_listed(self):
        other_event = make_event(self.organizer, self.venue, title="Other", slug="other")
        GigRole.objects.create(event=other_event, title="Somebody elses gig", role_type="MEDIA", slots_total=1)
        self.assertNotContains(self.client.get(self.detail_url), "Somebody elses gig")

    def test_owner_sees_management_links_and_others_do_not(self):
        role = self.make_role()
        edit_url = reverse("gigs:role_edit", args=[role.pk])
        add_url = reverse("gigs:role_create", args=[self.event.slug])
        self.client.force_login(self.organizer)
        response = self.client.get(self.detail_url)
        self.assertContains(response, edit_url)
        self.assertContains(response, add_url)
        self.client.force_login(self.attendee)
        response = self.client.get(self.detail_url)
        self.assertNotContains(response, edit_url)
        self.assertNotContains(response, add_url)
        self.client.logout()
        self.assertNotContains(self.client.get(self.detail_url), edit_url)


class GigGuardMatrixTests(EventTestBase):
    """Every organizer-only gigs URL against every role."""

    def setUp(self):
        self.event = make_event(self.organizer, self.venue)
        self.role = GigRole.objects.create(
            event=self.event, title="Acoustic set", role_type="ENTERTAINMENT", slots_total=2,
        )
        self.vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")
        self.performer = User.objects.create_user("perf", password="pw-12345-test", role="PERFORMER")
        self.application = GigApplication.objects.create(gig_role=self.role, applicant=self.performer)
        self.wrong_roles = {"VENDOR": self.vendor, "ATTENDEE": self.attendee, "PERFORMER": self.performer}
        self.events_list = reverse("events:list")

    def endpoints(self):
        return [
            ("role_create", "get", reverse("gigs:role_create", args=[self.event.slug])),
            ("role_edit", "get", reverse("gigs:role_edit", args=[self.role.pk])),
            ("role_delete", "post", reverse("gigs:role_delete", args=[self.role.pk])),
            ("event_applications", "get", reverse("gigs:event_applications", args=[self.event.slug])),
            ("review", "post", reverse("gigs:review", args=[self.application.pk])),
        ]

    def test_anonymous_is_sent_to_login(self):
        for name, method, url in self.endpoints():
            with self.subTest(endpoint=name):
                response = getattr(self.client, method)(url)
                self.assertEqual(response.status_code, 302)
                self.assertTrue(response.url.startswith(reverse("login:login")))

    def test_wrong_roles_are_bounced_and_change_nothing(self):
        for name, method, url in self.endpoints():
            for role, user in self.wrong_roles.items():
                with self.subTest(endpoint=name, role=role):
                    self.client.force_login(user)
                    response = getattr(self.client, method)(url)
                    self.assertEqual(response.status_code, 302)
                    self.assertEqual(response.url, self.events_list)
        self.assertTrue(GigRole.objects.filter(pk=self.role.pk).exists())
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, "PENDING")

    def test_the_owning_organizer_is_not_bounced(self):
        self.client.force_login(self.organizer)
        for name, method, url in self.endpoints():
            with self.subTest(endpoint=name):
                response = getattr(self.client, method)(url)
                self.assertIn(response.status_code, (200, 302))
                if response.status_code == 302:
                    self.assertNotEqual(response.url, self.events_list)


class GigsAdminTests(EventTestBase):
    def setUp(self):
        self.admin_user = User.objects.create_superuser("boss", "boss@example.com", "pw-12345-test")
        event = make_event(self.organizer, self.venue)
        self.role = GigRole.objects.create(
            event=event, title="Acoustic set", role_type="ENTERTAINMENT", slots_total=2,
        )
        for name, status in (("kiko", "WAITLISTED"), ("ana", "PENDING")):
            performer = User.objects.create_user(name, password="pw-12345-test", role="PERFORMER")
            GigApplication.objects.create(gig_role=self.role, applicant=performer, status=status)
        self.client.force_login(self.admin_user)

    def test_changelists_render(self):
        for name in ("admin:gigs_gigrole_changelist", "admin:gigs_gigapplication_changelist"):
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_applications_are_searchable_and_filterable(self):
        url = reverse("admin:gigs_gigapplication_changelist")
        searched = self.client.get(url, {"q": "kiko"})
        self.assertContains(searched, "kiko")
        self.assertNotContains(searched, "ana -&gt;")
        filtered = self.client.get(url, {"status__exact": "WAITLISTED"})
        self.assertContains(filtered, "kiko")
        self.assertNotContains(filtered, "ana -&gt;")


class GigApplicationModelTests(EventTestBase):
    def setUp(self):
        self.event = make_event(self.organizer, self.venue)
        self.role = GigRole.objects.create(
            event=self.event, title="Acoustic set", role_type="ENTERTAINMENT", slots_total=1,
        )

    def application(self, name, **overrides):
        performer = User.objects.create_user(name, password="pw-12345-test", role="PERFORMER")
        fields = dict(gig_role=self.role, applicant=performer)
        fields.update(overrides)
        return GigApplication.objects.create(**fields)

    def test_waitlisted_is_a_valid_status(self):
        application = self.application("p1", status="WAITLISTED")
        application.full_clean()  # raises ValidationError if the choice is missing

    def test_organizer_notes_default_to_blank(self):
        self.assertEqual(self.application("p1").organizer_notes, "")

    def test_status_constants_match_the_model_choices(self):
        constants = {
            APPLICATION_PENDING, APPLICATION_APPROVED, APPLICATION_WAITLISTED,
            APPLICATION_REJECTED, APPLICATION_WITHDRAWN,
        }
        self.assertEqual(constants, set(GigApplication.Status.values))

    def test_active_statuses_are_the_live_ones_only(self):
        self.assertEqual(
            set(ACTIVE_APPLICATION_STATUSES),
            {APPLICATION_PENDING, APPLICATION_APPROVED, APPLICATION_WAITLISTED},
        )

    def test_shared_review_stores_notes_on_gig_applications(self):
        application = self.application("p1")
        outcome = review_with_capacity(
            application, parent_field="gig_role", decision="APPROVED", notes="Bring your own mic",
        )
        self.assertEqual(outcome.result, REVIEWED)
        application.refresh_from_db()
        self.assertEqual(application.status, "APPROVED")
        self.assertEqual(application.organizer_notes, "Bring your own mic")
        self.assertIsNotNone(application.reviewed_at)

    def test_waitlisting_a_gig_application_when_the_role_is_full(self):
        self.application("p1", status="APPROVED")
        second = self.application("p2")
        full = review_with_capacity(second, parent_field="gig_role", decision="APPROVED", notes="x")
        self.assertEqual(full.result, FULL)
        waitlisted = review_with_capacity(
            second, parent_field="gig_role", decision="WAITLISTED", notes="You are next in line",
        )
        self.assertEqual(waitlisted.result, REVIEWED)
        second.refresh_from_db()
        self.assertEqual(second.status, "WAITLISTED")
        self.assertEqual(second.organizer_notes, "You are next in line")

    def test_notes_none_leaves_gig_notes_alone(self):
        application = self.application("p1", organizer_notes="keep me")
        review_with_capacity(application, parent_field="gig_role", decision="REJECTED")
        application.refresh_from_db()
        self.assertEqual(application.status, "REJECTED")
        self.assertEqual(application.organizer_notes, "keep me")


class GigApplicationFormTests(SimpleTestCase):
    def test_rate_and_note_are_both_optional(self):
        self.assertTrue(GigApplicationForm({"rate_amount": "", "cover_note": ""}).is_valid())

    def test_valid_rate_and_note(self):
        form = GigApplicationForm({"rate_amount": "1800", "cover_note": "Ten years of weddings"})
        self.assertTrue(form.is_valid())
        self.assertEqual(str(form.cleaned_data["rate_amount"]), "1800")

    def test_negative_rate_is_rejected(self):
        form = GigApplicationForm({"rate_amount": "-1", "cover_note": ""})
        self.assertFalse(form.is_valid())
        self.assertIn("negative", form.errors["rate_amount"][0])


class PerformerTestBase(EventTestBase):
    def setUp(self):
        self.event = make_event(self.organizer, self.venue)
        self.role = GigRole.objects.create(
            event=self.event, title="Acoustic set", role_type="ENTERTAINMENT",
            slots_total=1, pay_amount=1500,
        )
        self.performer = User.objects.create_user("kiko", password="pw-12345-test", role="PERFORMER")
        self.performer.profile.business_or_stage_name = "DJ Kiko"
        self.performer.profile.save()
        self.apply_url = reverse("gigs:apply", args=[self.role.pk])
        self.list_url = reverse("gigs:my_applications")
        self.detail_url = reverse("events:detail", args=[self.event.slug])

    def apply(self, rate="1800", note="Ten years of weddings", url=None):
        return self.client.post(url or self.apply_url, {"rate_amount": rate, "cover_note": note})

    def make_application(self, performer=None, **overrides):
        fields = dict(gig_role=self.role, applicant=performer or self.performer)
        fields.update(overrides)
        return GigApplication.objects.create(**fields)

    def other_performer(self, name="ana"):
        return User.objects.create_user(name, password="pw-12345-test", role="PERFORMER")


class ApplyToRoleTests(PerformerTestBase):
    def test_anonymous_goes_to_login(self):
        response = self.apply()
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.url)
        self.assertEqual(GigApplication.objects.count(), 0)

    def test_other_roles_cannot_apply(self):
        vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")
        for user in (self.organizer, vendor, self.attendee):
            self.client.force_login(user)
            self.assertEqual(self.apply().status_code, 302)
        self.assertEqual(GigApplication.objects.count(), 0)

    def test_performer_can_apply(self):
        self.client.force_login(self.performer)
        response = self.apply()
        self.assertRedirects(response, self.list_url, fetch_redirect_response=False)
        application = GigApplication.objects.get()
        self.assertEqual(application.applicant, self.performer)
        self.assertEqual(application.gig_role, self.role)
        self.assertEqual(application.status, "PENDING")
        self.assertEqual(str(application.rate_amount), "1800.00")
        self.assertEqual(application.cover_note, "Ten years of weddings")

    def test_blank_rate_means_the_listed_pay(self):
        self.client.force_login(self.performer)
        self.apply(rate="")
        self.assertIsNone(GigApplication.objects.get().rate_amount)

    def test_negative_rate_is_rejected(self):
        self.client.force_login(self.performer)
        response = self.apply(rate="-5")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "can&#x27;t be negative")
        self.assertEqual(GigApplication.objects.count(), 0)

    def test_duplicate_application_is_refused(self):
        self.client.force_login(self.performer)
        self.apply()
        response = self.apply(note="A different note")
        self.assertRedirects(response, self.list_url, fetch_redirect_response=False)
        self.assertEqual(GigApplication.objects.count(), 1)
        self.assertEqual(GigApplication.objects.get().cover_note, "Ten years of weddings")

    def test_applying_beyond_capacity_is_allowed(self):
        self.make_application(performer=self.other_performer(), status="APPROVED")  # the one slot is taken
        self.client.force_login(self.performer)
        self.apply()
        self.assertEqual(GigApplication.objects.filter(gig_role=self.role).count(), 2)

    def test_unpublished_event_returns_404(self):
        draft = make_event(self.organizer, self.venue, title="Draft", slug="draft", status="DRAFT")
        role = GigRole.objects.create(event=draft, title="Hidden", role_type="MEDIA", slots_total=1)
        self.client.force_login(self.performer)
        response = self.apply(url=reverse("gigs:apply", args=[role.pk]))
        self.assertEqual(response.status_code, 404)

    def test_ended_event_is_refused(self):
        past = timezone.now() - timedelta(days=2)
        old = make_event(self.organizer, self.venue, title="Old", slug="old",
                         start_at=past, end_at=past + timedelta(hours=3))
        role = GigRole.objects.create(event=old, title="Past gig", role_type="MEDIA", slots_total=1)
        self.client.force_login(self.performer)
        response = self.apply(url=reverse("gigs:apply", args=[role.pk]))
        self.assertRedirects(response, reverse("events:detail", args=[old.slug]), fetch_redirect_response=False)
        self.assertEqual(GigApplication.objects.count(), 0)

    def test_closed_role_is_refused(self):
        self.role.is_open = False
        self.role.save()
        self.client.force_login(self.performer)
        response = self.apply()
        self.assertRedirects(response, self.detail_url, fetch_redirect_response=False)
        self.assertEqual(GigApplication.objects.count(), 0)

    def test_passed_deadline_is_refused_but_the_deadline_day_is_fine(self):
        self.client.force_login(self.performer)
        self.role.apply_by = timezone.localdate() - timedelta(days=1)
        self.role.save()
        self.assertRedirects(self.apply(), self.detail_url, fetch_redirect_response=False)
        self.assertEqual(GigApplication.objects.count(), 0)
        self.role.apply_by = timezone.localdate()
        self.role.save()
        self.assertRedirects(self.apply(), self.list_url, fetch_redirect_response=False)
        self.assertEqual(GigApplication.objects.count(), 1)

    def test_blank_stage_name_blocks_applying(self):
        self.performer.profile.business_or_stage_name = ""
        self.performer.profile.save()
        self.client.force_login(self.performer)
        response = self.apply()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Add your stage name")
        self.assertEqual(GigApplication.objects.count(), 0)

    def test_apply_page_shows_the_role_and_the_stage_name(self):
        self.client.force_login(self.performer)
        response = self.client.get(self.apply_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Acoustic set")
        self.assertContains(response, "PHP 1500")
        self.assertContains(response, "DJ Kiko")

    def test_apply_page_mentions_a_missing_portfolio(self):
        self.client.force_login(self.performer)
        self.assertContains(self.client.get(self.apply_url), "Add a portfolio link")
        self.performer.profile.portfolio_url = "https://example.com/kiko"
        self.performer.profile.save()
        self.assertContains(self.client.get(self.apply_url), "https://example.com/kiko")

    def test_reapplying_after_withdrawing_reopens_the_same_row(self):
        old = self.make_application(
            status="WITHDRAWN", reviewed_at=timezone.now(),
            organizer_notes="Old note", rate_amount=1000, cover_note="First try",
        )
        self.client.force_login(self.performer)
        self.apply(rate="1700", note="Second try")
        self.assertEqual(GigApplication.objects.count(), 1)
        old.refresh_from_db()
        self.assertEqual(old.status, "PENDING")
        self.assertIsNone(old.reviewed_at)
        self.assertEqual(old.organizer_notes, "")
        self.assertEqual(str(old.rate_amount), "1700.00")
        self.assertEqual(old.cover_note, "Second try")

    def test_cannot_reapply_once_the_role_is_closed(self):
        self.make_application(status="WITHDRAWN")
        self.role.is_open = False
        self.role.save()
        self.client.force_login(self.performer)
        self.assertRedirects(self.apply(), self.detail_url, fetch_redirect_response=False)
        self.assertEqual(GigApplication.objects.get().status, "WITHDRAWN")


class WithdrawGigApplicationTests(PerformerTestBase):
    def withdraw_url(self, application):
        return reverse("gigs:withdraw", args=[application.pk])

    def test_withdraw_marks_withdrawn(self):
        application = self.make_application()
        self.client.force_login(self.performer)
        self.client.post(self.withdraw_url(application))
        application.refresh_from_db()
        self.assertEqual(application.status, "WITHDRAWN")

    def test_waitlisted_and_approved_can_be_withdrawn(self):
        for status in ("WAITLISTED", "APPROVED"):
            GigApplication.objects.all().delete()
            application = self.make_application(status=status)
            self.client.force_login(self.performer)
            self.client.post(self.withdraw_url(application))
            application.refresh_from_db()
            self.assertEqual(application.status, "WITHDRAWN")

    def test_rejected_cannot_be_withdrawn(self):
        application = self.make_application(status="REJECTED")
        self.client.force_login(self.performer)
        self.client.post(self.withdraw_url(application))
        application.refresh_from_db()
        self.assertEqual(application.status, "REJECTED")

    def test_requires_post(self):
        application = self.make_application()
        self.client.force_login(self.performer)
        self.assertEqual(self.client.get(self.withdraw_url(application)).status_code, 405)

    def test_cannot_withdraw_someone_elses_application(self):
        application = self.make_application(performer=self.other_performer())
        self.client.force_login(self.performer)
        self.assertEqual(self.client.post(self.withdraw_url(application)).status_code, 404)
        application.refresh_from_db()
        self.assertEqual(application.status, "PENDING")

    def test_other_roles_are_bounced(self):
        application = self.make_application()
        for user in (self.organizer, self.attendee):
            self.client.force_login(user)
            self.assertEqual(self.client.post(self.withdraw_url(application)).status_code, 302)
        application.refresh_from_db()
        self.assertEqual(application.status, "PENDING")

    def test_withdrawing_an_approved_performer_frees_the_slot(self):
        application = self.make_application(status="APPROVED")
        before = self.client.get(self.detail_url).context["gig_roles"][0]
        self.assertEqual(before.remaining, 0)
        self.client.force_login(self.performer)
        self.client.post(self.withdraw_url(application))
        after = self.client.get(self.detail_url).context["gig_roles"][0]
        self.assertEqual(after.remaining, 1)


class MyGigApplicationsTests(PerformerTestBase):
    def test_lists_only_the_performers_own_rows(self):
        self.make_application()
        self.make_application(performer=self.other_performer(), cover_note="Not mine")
        self.client.force_login(self.performer)
        response = self.client.get(self.list_url)
        self.assertEqual([a.applicant for a in response.context["applications"]], [self.performer])
        self.assertNotContains(response, "Not mine")

    def test_empty_state(self):
        self.client.force_login(self.performer)
        self.assertContains(self.client.get(self.list_url), "No applications yet")

    def test_non_performers_are_redirected(self):
        for user in (self.organizer, self.attendee):
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.list_url).status_code, 302)
        self.client.logout()
        self.assertIn("/login/", self.client.get(self.list_url).url)

    def test_row_details_and_organizer_note(self):
        self.make_application(status="WAITLISTED", organizer_notes="You are next in line", rate_amount=1800)
        self.client.force_login(self.performer)
        response = self.client.get(self.list_url)
        self.assertContains(response, "Acoustic set")
        self.assertContains(response, "Your rate: PHP 1800")
        self.assertContains(response, "Waitlisted")
        self.assertContains(response, "You are next in line")

    def test_listed_pay_is_shown_when_no_rate_was_given(self):
        self.make_application()
        self.client.force_login(self.performer)
        self.assertContains(self.client.get(self.list_url), "PHP 1500")

    def test_active_row_has_a_withdraw_button(self):
        application = self.make_application()
        self.client.force_login(self.performer)
        self.assertContains(self.client.get(self.list_url), reverse("gigs:withdraw", args=[application.pk]))

    def test_withdrawn_row_offers_reapply_only_while_the_role_is_open(self):
        self.make_application(status="WITHDRAWN")
        self.client.force_login(self.performer)
        self.assertContains(self.client.get(self.list_url), self.apply_url)
        self.role.is_open = False
        self.role.save()
        self.assertNotContains(self.client.get(self.list_url), self.apply_url)

    def test_rejected_row_has_no_actions(self):
        application = self.make_application(status="REJECTED")
        self.client.force_login(self.performer)
        response = self.client.get(self.list_url)
        self.assertNotContains(response, reverse("gigs:withdraw", args=[application.pk]))
        self.assertNotContains(response, self.apply_url)

    def test_query_count_does_not_grow_with_applications(self):
        self.client.force_login(self.performer)
        for i in range(3):
            event = make_event(self.organizer, self.venue, title=f"Event {i}", slug=f"event-{i}")
            role = GigRole.objects.create(event=event, title=f"Role {i}", role_type="MEDIA", slots_total=1)
            GigApplication.objects.create(gig_role=role, applicant=self.performer)
        with self.assertNumQueries(3):  # session, user, applications
            self.client.get(self.list_url)


class GigApplyButtonTests(PerformerTestBase):
    """Apply, Re-apply and the "Applied" badge on the GIGS card of the event page."""

    def setUp(self):
        super().setUp()
        self.my_gigs_url = reverse("gigs:my_applications")

    def page(self, user=None):
        if user is not None:
            self.client.force_login(user)
        return self.client.get(self.detail_url)

    def test_performer_sees_apply_on_an_accepting_role(self):
        response = self.page(self.performer)
        self.assertContains(response, self.apply_url)
        self.assertContains(response, ">Apply<")
        self.assertNotContains(response, "Re-apply")

    def test_no_apply_on_a_role_the_organizer_closed(self):
        self.role.is_open = False
        self.role.save()
        response = self.page(self.performer)
        self.assertNotContains(response, self.apply_url)
        self.assertContains(response, "Applications closed")

    def test_no_apply_after_the_deadline(self):
        self.role.apply_by = timezone.localdate() - timedelta(days=1)
        self.role.save()
        self.assertNotContains(self.page(self.performer), self.apply_url)

    def test_apply_on_the_deadline_day_is_still_offered(self):
        self.role.apply_by = timezone.localdate()
        self.role.save()
        self.assertContains(self.page(self.performer), self.apply_url)

    def test_no_apply_on_an_ended_event(self):
        past = timezone.now() - timedelta(days=2)
        old = make_event(self.organizer, self.venue, title="Old", slug="old",
                         start_at=past, end_at=past + timedelta(hours=3))
        role = GigRole.objects.create(event=old, title="Old gig", role_type="MEDIA", slots_total=1)
        self.client.force_login(self.performer)
        response = self.client.get(reverse("events:detail", args=[old.slug]))
        self.assertNotContains(response, reverse("gigs:apply", args=[role.pk]))

    def test_applied_role_shows_a_badge_instead_of_the_button(self):
        self.make_application()
        response = self.page(self.performer)
        self.assertContains(response, "Applied: PENDING")
        self.assertContains(response, self.my_gigs_url)
        self.assertNotContains(response, self.apply_url)

    def test_each_active_status_is_shown_in_its_own_badge(self):
        application = self.make_application()
        for status in ("APPROVED", "WAITLISTED", "REJECTED"):
            with self.subTest(status=status):
                application.status = status
                application.save()
                response = self.page(self.performer)
                self.assertContains(response, f"Applied: {status}")
                self.assertContains(response, f"status-{status.lower()}")
                self.assertNotContains(response, self.apply_url)

    def test_withdrawn_application_offers_reapply(self):
        self.make_application(status=APPLICATION_WITHDRAWN)
        response = self.page(self.performer)
        self.assertContains(response, "Re-apply")
        self.assertContains(response, self.apply_url)
        self.assertNotContains(response, "Applied: WITHDRAWN")

    def test_withdrawn_application_on_a_closed_role_offers_nothing(self):
        self.make_application(status=APPLICATION_WITHDRAWN)
        self.role.is_open = False
        self.role.save()
        response = self.page(self.performer)
        self.assertNotContains(response, "Re-apply")
        self.assertNotContains(response, self.apply_url)

    def test_another_performers_application_does_not_hide_my_button(self):
        self.make_application(performer=self.other_performer())
        response = self.page(self.performer)
        self.assertContains(response, self.apply_url)
        self.assertNotContains(response, "Applied: PENDING")

    def test_only_performers_see_apply_controls(self):
        vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")
        self.assertNotContains(self.client.get(self.detail_url), self.apply_url)  # anonymous
        for name, user in (("organizer", self.organizer), ("attendee", self.attendee), ("vendor", vendor)):
            with self.subTest(role=name):
                self.assertNotContains(self.page(user), self.apply_url)

    def test_my_gigs_link_in_the_navbar_is_performer_only(self):
        vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")
        home = reverse("home:home")
        self.assertNotContains(self.client.get(home), self.my_gigs_url)  # anonymous
        self.client.force_login(self.performer)
        self.assertContains(self.client.get(home), ">My gigs<")
        for name, user in (("organizer", self.organizer), ("attendee", self.attendee), ("vendor", vendor)):
            with self.subTest(role=name):
                self.client.force_login(user)
                self.assertNotContains(self.client.get(home), self.my_gigs_url)

    def test_more_roles_do_not_add_queries(self):
        """The performer's statuses are loaded in one query, not one per role."""
        self.client.force_login(self.performer)
        self.client.get(self.detail_url)  # warm up caches that are not per-request
        with CaptureQueriesContext(connection) as one_role:
            self.client.get(self.detail_url)
        for n in range(4):
            role = GigRole.objects.create(
                event=self.event, title=f"Extra {n}", role_type="OPERATIONS", slots_total=2,
            )
            self.make_application(gig_role=role)
        with CaptureQueriesContext(connection) as five_roles:
            self.client.get(self.detail_url)
        self.assertEqual(len(five_roles), len(one_role))


class PerformerGuardMatrixTests(EventTestBase):
    """Every performer-only gigs URL against every role."""

    def setUp(self):
        self.event = make_event(self.organizer, self.venue)
        self.role = GigRole.objects.create(
            event=self.event, title="Acoustic set", role_type="ENTERTAINMENT", slots_total=2,
        )
        self.performer = User.objects.create_user("perf", password="pw-12345-test", role="PERFORMER")
        self.vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")
        self.application = GigApplication.objects.create(gig_role=self.role, applicant=self.performer)
        self.wrong_roles = {"ORGANIZER": self.organizer, "VENDOR": self.vendor, "ATTENDEE": self.attendee}
        self.events_list = reverse("events:list")

    def endpoints(self):
        """(name, method, url). Withdraw is last because it changes the application."""
        return [
            ("apply", "get", reverse("gigs:apply", args=[self.role.pk])),
            ("my_applications", "get", reverse("gigs:my_applications")),
            ("withdraw", "post", reverse("gigs:withdraw", args=[self.application.pk])),
        ]

    def test_anonymous_is_sent_to_login(self):
        for name, method, url in self.endpoints():
            with self.subTest(endpoint=name):
                response = getattr(self.client, method)(url)
                self.assertEqual(response.status_code, 302)
                self.assertTrue(response.url.startswith(reverse("login:login")))
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, APPLICATION_PENDING)

    def test_wrong_roles_are_bounced_and_change_nothing(self):
        for name, method, url in self.endpoints():
            for role, user in self.wrong_roles.items():
                with self.subTest(endpoint=name, role=role):
                    self.client.force_login(user)
                    response = getattr(self.client, method)(url)
                    self.assertEqual(response.status_code, 302)
                    self.assertEqual(response.url, self.events_list)
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, APPLICATION_PENDING)
        self.assertEqual(GigApplication.objects.count(), 1)

    def test_the_performer_is_not_bounced(self):
        self.client.force_login(self.performer)
        for name, method, url in self.endpoints():
            with self.subTest(endpoint=name):
                response = getattr(self.client, method)(url)
                self.assertIn(response.status_code, (200, 302))
                if response.status_code == 302:
                    self.assertNotEqual(response.url, self.events_list)


class GigEventApplicationsPageTests(PerformerTestBase):
    """The organizer's page listing every application, role by role."""

    def setUp(self):
        super().setUp()
        self.url = reverse("gigs:event_applications", args=[self.event.slug])

    def test_owner_sees_the_performer_and_the_application(self):
        self.performer.profile.portfolio_url = "https://example.com/kiko"
        self.performer.profile.save()
        self.make_application(rate_amount=1800, cover_note="Ten years of weddings")
        self.client.force_login(self.organizer)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "DJ Kiko")
        self.assertContains(response, "PHP 1800")
        self.assertContains(response, "Ten years of weddings")
        self.assertContains(response, 'href="https://example.com/kiko" target="_blank" rel="noopener noreferrer"')

    def test_blank_rate_shows_the_listed_pay(self):
        self.make_application()
        self.client.force_login(self.organizer)
        self.assertContains(self.client.get(self.url), "PHP 1500")
        self.assertContains(self.client.get(self.url), "(listed)")

    def test_other_organizer_gets_404(self):
        other = User.objects.create_user("org2", password="pw-12345-test", role="ORGANIZER")
        self.client.force_login(other)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_non_organizers_are_redirected(self):
        vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")
        for user in (self.performer, self.attendee, vendor):
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_anonymous_goes_to_login(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.url)

    def test_other_events_applications_are_not_listed(self):
        other_event = make_event(self.organizer, self.venue, title="Other", slug="other")
        other_role = GigRole.objects.create(event=other_event, title="Elsewhere", role_type="MEDIA", slots_total=1)
        rival = self.other_performer("rival")
        rival.profile.business_or_stage_name = "Rival Act"
        rival.profile.save()
        GigApplication.objects.create(gig_role=other_role, applicant=rival)
        self.client.force_login(self.organizer)
        response = self.client.get(self.url)
        self.assertNotContains(response, "Rival Act")
        self.assertNotContains(response, "Elsewhere")

    def test_role_shows_approved_count_and_waitlisted_status(self):
        self.make_application(status="APPROVED")
        self.make_application(performer=self.other_performer(), status="WAITLISTED")
        self.client.force_login(self.organizer)
        response = self.client.get(self.url)
        self.assertEqual(response.context["roles"][0].approved, 1)
        self.assertContains(response, "Waitlisted")

    def test_withdrawn_application_is_listed_without_a_form(self):
        application = self.make_application(status=APPLICATION_WITHDRAWN)
        self.client.force_login(self.organizer)
        response = self.client.get(self.url)
        self.assertContains(response, "Withdrawn by performer")
        self.assertNotContains(response, reverse("gigs:review", args=[application.pk]))

    def test_empty_states(self):
        self.client.force_login(self.organizer)
        self.assertContains(self.client.get(self.url), "No applications for this role yet")
        empty = make_event(self.organizer, self.venue, title="Empty", slug="empty")
        response = self.client.get(reverse("gigs:event_applications", args=[empty.slug]))
        self.assertContains(response, "No gig roles yet")

    def test_query_count_does_not_grow_with_applications(self):
        self.client.force_login(self.organizer)
        for i in range(3):
            self.make_application(performer=self.other_performer(f"p{i}"))
        with self.assertNumQueries(5):  # session, user, event, roles, applications
            self.client.get(self.url)

    def test_event_page_links_to_applications_for_owner_only(self):
        self.client.force_login(self.organizer)
        self.assertContains(self.client.get(self.detail_url), self.url)
        self.client.force_login(self.performer)
        self.assertNotContains(self.client.get(self.detail_url), self.url)
        self.client.logout()
        self.assertNotContains(self.client.get(self.detail_url), self.url)


class ReviewGigApplicationTests(PerformerTestBase):
    """Approve, waitlist and reject, with the shared capacity rule."""

    def setUp(self):
        super().setUp()
        self.application = self.make_application()
        self.review_url = reverse("gigs:review", args=[self.application.pk])
        self.page_url = reverse("gigs:event_applications", args=[self.event.slug])

    def rival(self, name="rival", **overrides):
        return self.make_application(performer=self.other_performer(name), **overrides)

    def review(self, decision, notes="", url=None):
        return self.client.post(url or self.review_url, {"decision": decision, "organizer_notes": notes})

    def refresh(self):
        self.application.refresh_from_db()
        return self.application

    def test_approve_sets_status_notes_and_reviewed_at(self):
        self.client.force_login(self.organizer)
        response = self.review("APPROVED", "Soundcheck at 5 PM")
        self.assertRedirects(response, self.page_url, fetch_redirect_response=False)
        application = self.refresh()
        self.assertEqual(application.status, "APPROVED")
        self.assertEqual(application.organizer_notes, "Soundcheck at 5 PM")
        self.assertIsNotNone(application.reviewed_at)

    def test_waitlist_and_reject(self):
        self.client.force_login(self.organizer)
        self.review("WAITLISTED")
        self.assertEqual(self.refresh().status, "WAITLISTED")
        self.review("REJECTED", "Not a fit this time")
        self.assertEqual(self.refresh().status, "REJECTED")

    def test_performer_sees_the_organizers_note(self):
        self.client.force_login(self.organizer)
        self.review("REJECTED", "Not a fit this time")
        self.client.force_login(self.performer)
        response = self.client.get(self.list_url)
        self.assertContains(response, "Not a fit this time")
        self.assertContains(response, "Rejected")

    def test_approve_beyond_capacity_is_refused(self):
        self.rival(status="APPROVED")  # the role has 1 slot and it is taken
        self.client.force_login(self.organizer)
        response = self.review("APPROVED")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.refresh().status, "PENDING")
        self.assertContains(self.client.get(self.page_url), "slot(s) for Acoustic set are taken")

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

    def test_rejecting_an_approved_performer_frees_the_slot(self):
        self.application.status = "APPROVED"
        self.application.save()
        other = self.rival(status="WAITLISTED")
        self.client.force_login(self.organizer)
        self.review("REJECTED")
        self.review("APPROVED", url=reverse("gigs:review", args=[other.pk]))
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
        self.assertContains(self.client.get(self.page_url), "Withdrawn by performer")

    def test_invalid_decision_changes_nothing(self):
        self.client.force_login(self.organizer)
        self.review("WITHDRAWN")
        self.assertEqual(self.refresh().status, "PENDING")
        self.assertIsNone(self.refresh().reviewed_at)
        self.assertContains(self.client.get(self.page_url), "Choose approve, waitlist or reject")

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

    def test_performer_and_attendee_cannot_review(self):
        for user in (self.performer, self.attendee):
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

    def test_page_disables_the_button_for_the_current_status(self):
        self.application.status = "WAITLISTED"
        self.application.save()
        self.client.force_login(self.organizer)
        html = self.client.get(self.page_url).content.decode()
        self.assertIn('value="WAITLISTED" class="button button-sm" disabled', html)
        self.assertNotIn('value="APPROVED" class="button primary-green button-sm" disabled', html)

    def test_approving_updates_slots_left_on_the_event_page(self):
        self.client.force_login(self.organizer)
        self.assertContains(self.client.get(self.detail_url), "1 of 1 slots left")
        self.review("APPROVED")
        self.assertContains(self.client.get(self.detail_url), "Full")
        self.review("REJECTED")
        self.assertContains(self.client.get(self.detail_url), "1 of 1 slots left")


class GigDirectoryTests(EventTestBase):
    """The public gig directory at /gigs/ (a JOIN across role, event, venue and district)."""

    def setUp(self):
        self.event = make_event(self.organizer, self.venue)
        self.url = reverse("gigs:role_directory")

    def make_role(self, event=None, **overrides):
        fields = dict(event=event or self.event, title="Acoustic set", role_type="ENTERTAINMENT", slots_total=2)
        fields.update(overrides)
        return GigRole.objects.create(**fields)

    def test_anonymous_can_open_it_and_sees_an_open_role(self):
        self.make_role(pay_amount=1500)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Acoustic set")
        self.assertContains(response, "PHP 1500")
        self.assertContains(response, "Cebu City")
        self.assertContains(response, reverse("events:detail", args=[self.event.slug]))

    def test_empty_state(self):
        self.assertContains(self.client.get(self.url), "No gigs are open right now")

    def test_pay_to_be_agreed_and_open_ended_deadline(self):
        self.make_role()
        response = self.client.get(self.url)
        self.assertContains(response, "To be agreed")
        self.assertContains(response, "Open")

    def test_closed_roles_are_hidden(self):
        self.make_role(is_open=False)
        self.assertContains(self.client.get(self.url), "No gigs are open right now")

    def test_passed_deadline_is_hidden_but_deadline_day_is_shown(self):
        self.make_role(title="Late one", apply_by=timezone.localdate() - timedelta(days=1))
        self.make_role(title="Last day", apply_by=timezone.localdate())
        response = self.client.get(self.url)
        self.assertNotContains(response, "Late one")
        self.assertContains(response, "Last day")

    def test_ended_draft_and_cancelled_events_are_hidden(self):
        past = timezone.now() - timedelta(days=2)
        old = make_event(self.organizer, self.venue, title="Old", slug="old",
                         start_at=past, end_at=past + timedelta(hours=3))
        draft = make_event(self.organizer, self.venue, title="Draft", slug="draft", status="DRAFT")
        cancelled = make_event(self.organizer, self.venue, title="Cancelled", slug="cancelled", status="CANCELLED")
        for i, event in enumerate((old, draft, cancelled)):
            self.make_role(event=event, title=f"Hidden {i}")
        response = self.client.get(self.url)
        for i in range(3):
            self.assertNotContains(response, f"Hidden {i}")

    def test_slots_left_and_full(self):
        role = self.make_role(slots_total=2)
        first = User.objects.create_user("p1", password="pw-12345-test", role="PERFORMER")
        second = User.objects.create_user("p2", password="pw-12345-test", role="PERFORMER")
        GigApplication.objects.create(gig_role=role, applicant=first, status="APPROVED")
        GigApplication.objects.create(gig_role=role, applicant=second, status="PENDING")
        self.assertContains(self.client.get(self.url), "1 of 2")
        GigApplication.objects.filter(gig_role=role, status="PENDING").update(status="APPROVED")
        response = self.client.get(self.url)
        self.assertContains(response, "Full")
        self.assertNotContains(response, "0 of 2")

    def test_roles_are_ordered_by_event_start(self):
        later = make_event(self.organizer, self.venue, title="Later", slug="later",
                           start_at=timezone.now() + timedelta(days=9),
                           end_at=timezone.now() + timedelta(days=9, hours=3))
        self.make_role(event=later, title="Zed role")
        self.make_role(title="Alpha role")
        titles = [r.title for r in self.client.get(self.url).context["roles"]]
        self.assertEqual(titles, ["Alpha role", "Zed role"])

    def test_directory_is_one_query_however_many_roles(self):
        for i in range(4):
            self.make_role(title=f"Role {i}")
        with self.assertNumQueries(1):
            rows = list(open_gig_roles())
            self.assertEqual(rows[0].event.venue.district.name, "Cebu City")
            self.assertEqual(len(rows), 4)

    def test_gigs_nav_link_is_shown_to_everyone(self):
        self.assertContains(self.client.get(reverse("home:home")), f'href="{self.url}"')
        self.client.force_login(self.attendee)
        self.assertContains(self.client.get(reverse("home:home")), f'href="{self.url}"')


class MyGigsFindButtonTests(PerformerTestBase):
    def test_find_open_gigs_button_goes_to_the_directory(self):
        self.client.force_login(self.performer)
        response = self.client.get(self.list_url)
        self.assertContains(response, reverse("gigs:role_directory"))
        self.assertContains(response, "Find open gigs")