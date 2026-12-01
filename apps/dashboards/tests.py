from datetime import timedelta

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from apps.events.models import RSVP
from apps.events.tests import EventTestBase, make_event
from apps.gigs.models import GigApplication, GigRole

User = get_user_model()


class DashboardRedirectTests(EventTestBase):
    def setUp(self):
        self.url = reverse("dashboards:home")

    def test_anonymous_goes_to_login(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.url)

    def test_each_role_lands_on_its_own_page(self):
        performer = User.objects.create_user("perf", password="pw-12345-test", role="PERFORMER")
        vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")
        expected = {
            performer: reverse("dashboards:performer"),
            self.attendee: reverse("dashboards:attendee"),
            self.organizer: reverse("events:mine"),
            vendor: reverse("vendors:my_applications"),
        }
        for user, target in expected.items():
            with self.subTest(role=user.role):
                self.client.force_login(user)
                self.assertRedirects(self.client.get(self.url), target, fetch_redirect_response=False)


class DashboardGuardTests(EventTestBase):
    """Each role dashboard is for that role only."""

    def setUp(self):
        self.performer = User.objects.create_user("perf", password="pw-12345-test", role="PERFORMER")
        self.vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")
        self.urls = {
            "performer": reverse("dashboards:performer"),
            "attendee": reverse("dashboards:attendee"),
        }
        self.allowed = {"performer": self.performer, "attendee": self.attendee}

    def test_anonymous_is_sent_to_login(self):
        for name, url in self.urls.items():
            with self.subTest(dashboard=name):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn("/login/", response.url)

    def test_wrong_roles_are_bounced_to_the_events_list(self):
        everyone = [self.organizer, self.attendee, self.performer, self.vendor]
        for name, url in self.urls.items():
            for user in everyone:
                if user is self.allowed[name]:
                    continue
                with self.subTest(dashboard=name, role=user.role):
                    self.client.force_login(user)
                    response = self.client.get(url)
                    self.assertRedirects(response, reverse("events:list"), fetch_redirect_response=False)

    def test_the_right_role_gets_the_page(self):
        for name, url in self.urls.items():
            with self.subTest(dashboard=name):
                self.client.force_login(self.allowed[name])
                self.assertEqual(self.client.get(url).status_code, 200)


class PerformerDashboardTests(EventTestBase):
    def setUp(self):
        self.performer = User.objects.create_user("perf", password="pw-12345-test", role="PERFORMER")
        self.url = reverse("dashboards:performer")
        self.event = make_event(self.organizer, self.venue, title="Night Market", slug="night-market")
        self.client.force_login(self.performer)

    def make_gig(self, event=None, title="Acoustic set", **overrides):
        return GigRole.objects.create(
            event=event or self.event, title=title, role_type="ENTERTAINMENT", slots_total=3, **overrides,
        )

    def apply(self, role, status="APPROVED", performer=None, **overrides):
        return GigApplication.objects.create(
            gig_role=role, applicant=performer or self.performer, status=status, **overrides,
        )

    def other_performer(self, name="rival"):
        return User.objects.create_user(name, password="pw-12345-test", role="PERFORMER")

    def test_empty_state_and_zero_tiles(self):
        response = self.client.get(self.url)
        self.assertContains(response, "Nothing booked yet")
        self.assertEqual([count for _, count in response.context["tiles"]], [0, 0, 0, 0, 0])

    def test_only_approved_gigs_are_on_the_schedule(self):
        for i, status in enumerate(("PENDING", "WAITLISTED", "REJECTED", "WITHDRAWN")):
            self.apply(self.make_gig(title=f"Not booked {i}"), status=status)
        self.apply(self.make_gig(title="Booked gig"))
        response = self.client.get(self.url)
        self.assertEqual([a.gig_role.title for a in response.context["schedule"]], ["Booked gig"])
        self.assertNotContains(response, "Not booked")

    def test_other_performers_gigs_are_not_shown(self):
        self.apply(self.make_gig(title="Rival gig"), performer=self.other_performer())
        self.assertNotContains(self.client.get(self.url), "Rival gig")

    def test_ended_draft_and_cancelled_events_are_not_scheduled(self):
        past = timezone.now() - timedelta(days=2)
        old = make_event(self.organizer, self.venue, title="Old", slug="old",
                         start_at=past, end_at=past + timedelta(hours=3))
        draft = make_event(self.organizer, self.venue, title="Draft", slug="draft", status="DRAFT")
        cancelled = make_event(self.organizer, self.venue, title="Cancelled", slug="cancelled", status="CANCELLED")
        for i, event in enumerate((old, draft, cancelled)):
            self.apply(self.make_gig(event=event, title=f"Hidden {i}"))
        response = self.client.get(self.url)
        for i in range(3):
            self.assertNotContains(response, f"Hidden {i}")

    def test_schedule_is_ordered_by_call_time_falling_back_to_event_start(self):
        now = timezone.now()
        later = make_event(self.organizer, self.venue, title="Later", slug="later",
                           start_at=now + timedelta(days=9), end_at=now + timedelta(days=9, hours=4))
        self.apply(self.make_gig(event=later, title="C no call time"))             # day 9
        self.apply(self.make_gig(title="B call time", call_time=now + timedelta(days=5)))  # day 5
        self.apply(self.make_gig(title="A event start"))                            # day 2
        titles = [a.gig_role.title for a in self.client.get(self.url).context["schedule"]]
        self.assertEqual(titles, ["A event start", "B call time", "C no call time"])

    def test_status_tiles_count_every_status(self):
        for i, status in enumerate(("PENDING", "PENDING", "APPROVED", "WAITLISTED", "REJECTED", "WITHDRAWN")):
            self.apply(self.make_gig(title=f"Role {i}"), status=status)
        self.apply(self.make_gig(title="Rival"), performer=self.other_performer())
        tiles = dict(self.client.get(self.url).context["tiles"])
        self.assertEqual(tiles, {"Pending": 2, "Approved": 1, "Waitlisted": 1, "Rejected": 1, "Withdrawn": 1})

    def test_shows_rate_pay_and_notes(self):
        self.apply(self.make_gig(pay_amount=1500), rate_amount=1800, organizer_notes="Soundcheck at 5 PM")
        response = self.client.get(self.url)
        self.assertContains(response, "PHP 1800")
        self.assertContains(response, "Soundcheck at 5 PM")

    def test_query_count_is_fixed(self):
        for i in range(4):
            self.apply(self.make_gig(title=f"Role {i}"))
        with self.assertNumQueries(4):  # session, user, status counts, schedule
            self.client.get(self.url)


class AttendeeDashboardTests(EventTestBase):
    def setUp(self):
        self.url = reverse("dashboards:attendee")
        self.event = make_event(self.organizer, self.venue, title="Night Market", slug="night-market")
        self.client.force_login(self.attendee)

    def rsvp(self, event=None, status="GOING", user=None, party_size=1):
        return RSVP.objects.create(event=event or self.event, user=user or self.attendee,
                                   status=status, party_size=party_size)

    def extra_event(self, title, **overrides):
        slug = title.lower().replace(" ", "-")
        return make_event(self.organizer, self.venue, title=title, slug=slug, **overrides)

    def test_empty_state(self):
        response = self.client.get(self.url)
        self.assertContains(response, "No upcoming events yet")
        self.assertFalse(response.context["has_any"])

    def test_rsvps_are_grouped_by_status(self):
        self.rsvp(self.extra_event("Going one"), "GOING")
        self.rsvp(self.extra_event("Interested one"), "INTERESTED")
        self.rsvp(self.extra_event("Saved one"), "SAVED")
        groups = {label: [r.event.title for r in rsvps]
                  for label, rsvps in self.client.get(self.url).context["groups"]}
        self.assertEqual(groups, {"Going": ["Going one"], "Interested": ["Interested one"],
                                  "Saved for later": ["Saved one"]})

    def test_people_going_adds_party_sizes_of_going_only(self):
        self.rsvp(self.extra_event("A"), "GOING", party_size=3)
        self.rsvp(self.extra_event("B"), "GOING", party_size=2)
        self.rsvp(self.extra_event("C"), "INTERESTED", party_size=9)
        self.assertEqual(self.client.get(self.url).context["people_going"], 5)

    def test_events_are_listed_soonest_first(self):
        now = timezone.now()
        later = self.extra_event("Later", start_at=now + timedelta(days=8), end_at=now + timedelta(days=8, hours=3))
        self.rsvp(later)
        self.rsvp(self.event)
        titles = [r.event.title for r in self.client.get(self.url).context["groups"][0][1]]
        self.assertEqual(titles, ["Night Market", "Later"])

    def test_ended_draft_and_cancelled_events_are_hidden(self):
        past = timezone.now() - timedelta(days=2)
        hidden = [
            self.extra_event("Old one", start_at=past, end_at=past + timedelta(hours=3)),
            self.extra_event("Draft one", status="DRAFT"),
            self.extra_event("Cancelled one", status="CANCELLED"),
        ]
        for event in hidden:
            self.rsvp(event)
        response = self.client.get(self.url)
        for title in ("Old one", "Draft one", "Cancelled one"):
            self.assertNotContains(response, title)
        self.assertContains(response, "No upcoming events yet")

    def test_other_users_rsvps_are_not_shown(self):
        other = User.objects.create_user("att2", password="pw-12345-test", role="ATTENDEE")
        self.rsvp(user=other)
        self.assertContains(self.client.get(self.url), "No upcoming events yet")

    def test_party_size_is_shown_for_going_only(self):
        self.rsvp(self.event, "GOING", party_size=4)
        response = self.client.get(self.url)
        self.assertContains(response, "<td>4</td>")

    def test_query_count_is_fixed(self):
        for i in range(4):
            self.rsvp(self.extra_event(f"Event {i}"), ["GOING", "INTERESTED", "SAVED", "GOING"][i])
        with self.assertNumQueries(3):  # session, user, rsvps
            self.client.get(self.url)
