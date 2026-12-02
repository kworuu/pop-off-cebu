from datetime import timedelta

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from apps.events.constants import EVENT_PENDING
from apps.events.tests import EventTestBase, make_event

User = get_user_model()


class HomeTests(EventTestBase):
    def test_empty_state_when_no_events(self):
        response = self.client.get(reverse("home:home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No pop-ups are scheduled yet")

    def test_shows_next_up_and_coming_events(self):
        now = timezone.now()
        make_event(self.organizer, self.venue, title="First one", slug="first",
                   start_at=now + timedelta(days=1), end_at=now + timedelta(days=1, hours=3))
        make_event(self.organizer, self.venue, title="Second one", slug="second",
                   start_at=now + timedelta(days=2), end_at=now + timedelta(days=2, hours=3))
        make_event(self.organizer, self.venue, title="Hidden draft", slug="draft",
                   status=EVENT_PENDING)
        response = self.client.get(reverse("home:home"))
        self.assertEqual(response.context["next_up"].title, "First one")
        self.assertEqual([e.title for e in response.context["coming"]], ["Second one"])
        self.assertNotContains(response, "Hidden draft")

    def test_anonymous_lanes_point_to_registration(self):
        response = self.client.get(reverse("home:home"))
        urls = {lane["url"] for lane in response.context["lanes"]}
        self.assertEqual(urls, {reverse("register:register")})

    def test_organizer_lane_goes_to_create(self):
        self.client.force_login(self.organizer)
        response = self.client.get(reverse("home:home"))
        organizer_lane = response.context["lanes"][0]
        self.assertEqual(organizer_lane["url"], reverse("events:create"))


class LaneRoutingTests(EventTestBase):
    def lane_urls(self):
        response = self.client.get(reverse("home:home"))
        return {lane["title"]: lane["url"] for lane in response.context["lanes"]}

    def test_vendor_lane_goes_to_booth_directory_for_vendors(self):
        vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")
        self.client.force_login(vendor)
        self.assertEqual(self.lane_urls()["Vendor"], reverse("vendors:booth_directory"))

    def test_vendor_lane_goes_to_events_for_other_roles(self):
        for user in (self.attendee, self.organizer):
            self.client.force_login(user)
            self.assertEqual(self.lane_urls()["Vendor"], reverse("events:list"))

    def test_vendors_other_lanes_still_go_to_events(self):
        vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")
        self.client.force_login(vendor)
        urls = self.lane_urls()
        for title in ("Organizer", "Performer", "Attendee"):
            self.assertEqual(urls[title], reverse("events:list"))

    def test_vendor_lane_for_anonymous_still_points_to_registration(self):
        self.assertEqual(self.lane_urls()["Vendor"], reverse("register:register"))

    def test_performer_lane_goes_to_the_gig_directory_for_performers(self):
        performer = User.objects.create_user("perf", password="pw-12345-test", role="PERFORMER")
        self.client.force_login(performer)
        self.assertEqual(self.lane_urls()["Performer"], reverse("gigs:role_directory"))

    def test_performer_lane_goes_to_events_for_other_roles(self):
        for user in (self.attendee, self.organizer):
            self.client.force_login(user)
            self.assertEqual(self.lane_urls()["Performer"], reverse("events:list"))

    def test_performers_other_lanes_still_go_to_events(self):
        performer = User.objects.create_user("perf", password="pw-12345-test", role="PERFORMER")
        self.client.force_login(performer)
        urls = self.lane_urls()
        for title in ("Organizer", "Vendor", "Attendee"):
            self.assertEqual(urls[title], reverse("events:list"))

    def test_performer_lane_for_anonymous_points_to_registration(self):
        self.assertEqual(self.lane_urls()["Performer"], reverse("register:register"))

    def test_hero_button_for_non_organizers_goes_to_the_dashboard(self):
        for user in (self.attendee, User.objects.create_user("perf", password="pw-12345-test", role="PERFORMER")):
            self.client.force_login(user)
            cta = self.client.get(reverse("home:home")).context["secondary_cta"]
            self.assertEqual(cta, {"label": "My dashboard", "url": reverse("dashboards:home")})

    def test_hero_button_for_organizers_still_hosts_an_event(self):
        self.client.force_login(self.organizer)
        cta = self.client.get(reverse("home:home")).context["secondary_cta"]
        self.assertEqual(cta["url"], reverse("events:create"))