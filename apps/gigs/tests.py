from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone

from apps.core.capacity import FULL, REVIEWED, review_with_capacity
from apps.events.tests import EventTestBase, make_event

from .constants import (
    ACTIVE_APPLICATION_STATUSES, APPLICATION_APPROVED, APPLICATION_PENDING,
    APPLICATION_REJECTED, APPLICATION_WAITLISTED, APPLICATION_WITHDRAWN,
)
from .forms import GigRoleForm
from .models import GigApplication, GigRole
from .rules import is_accepting_applications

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
        self.wrong_roles = {"VENDOR": self.vendor, "ATTENDEE": self.attendee, "PERFORMER": self.performer}
        self.events_list = reverse("events:list")

    def endpoints(self):
        return [
            ("role_create", "get", reverse("gigs:role_create", args=[self.event.slug])),
            ("role_edit", "get", reverse("gigs:role_edit", args=[self.role.pk])),
            ("role_delete", "post", reverse("gigs:role_delete", args=[self.role.pk])),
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