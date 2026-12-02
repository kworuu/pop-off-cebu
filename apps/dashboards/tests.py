from datetime import timedelta

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from apps.events.models import RSVP, Event
from apps.events.tests import EventTestBase, make_event
from apps.gigs.models import GigApplication, GigRole
from apps.permits.models import EventPermit, PermitType, VendorCompliance
from apps.vendors.models import BoothApplication, BoothTier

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
            self.organizer: reverse("dashboards:organizer"),
            vendor: reverse("dashboards:vendor"),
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
            "vendor": reverse("dashboards:vendor"),
            "organizer": reverse("dashboards:organizer"),
        }
        self.allowed = {
            "performer": self.performer, "attendee": self.attendee,
            "vendor": self.vendor, "organizer": self.organizer,
        }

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


class VendorDashboardTests(EventTestBase):
    def setUp(self):
        self.vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")
        self.url = reverse("dashboards:vendor")
        self.event = make_event(self.organizer, self.venue, title="Night Market", slug="night-market")
        self.tier = self.make_tier(self.event)
        self.client.force_login(self.vendor)

    def make_tier(self, event, name="Dry goods", **overrides):
        fields = dict(event=event, name=name, booth_category="DRY_GOODS",
                      max_width_m=2, max_depth_m=2, power_watts=0, fee=500, slots_total=5)
        fields.update(overrides)
        return BoothTier.objects.create(**fields)

    def apply(self, tier=None, status="APPROVED", vendor=None, **overrides):
        return BoothApplication.objects.create(
            booth_tier=tier or self.tier, vendor=vendor or self.vendor,
            product_description="Candles", status=status, **overrides,
        )

    def other_vendor(self, name="ven2"):
        return User.objects.create_user(name, password="pw-12345-test", role="VENDOR")

    def test_empty_state_and_zero_tiles(self):
        response = self.client.get(self.url)
        self.assertContains(response, "No booths confirmed yet")
        self.assertContains(response, "No applications yet")
        self.assertEqual([count for _, count in response.context["tiles"]], [0, 0, 0, 0, 0])

    def test_status_tiles_count_every_status(self):
        for i, status in enumerate(("PENDING", "PENDING", "APPROVED", "WAITLISTED", "REJECTED", "WITHDRAWN")):
            self.apply(self.make_tier(self.event, name=f"Tier {i}"), status=status)
        self.apply(self.make_tier(self.event, name="Rival tier"), vendor=self.other_vendor())
        tiles = dict(self.client.get(self.url).context["tiles"])
        self.assertEqual(tiles, {"Pending": 2, "Approved": 1, "Waitlisted": 1, "Rejected": 1, "Withdrawn": 1})

    def test_only_approved_upcoming_booths_are_listed(self):
        past = timezone.now() - timedelta(days=2)
        old = make_event(self.organizer, self.venue, title="Old", slug="old",
                         start_at=past, end_at=past + timedelta(hours=3))
        draft = make_event(self.organizer, self.venue, title="Draft", slug="draft", status="DRAFT")
        self.apply(self.make_tier(old, name="Ended booth"))
        self.apply(self.make_tier(draft, name="Draft booth"))
        self.apply(self.make_tier(self.event, name="Pending booth"), status="PENDING")
        self.apply(self.make_tier(self.event, name="Rival booth"), vendor=self.other_vendor())
        self.apply(self.make_tier(self.event, name="Booked booth"))
        self.assertEqual([a.booth_tier.name for a in self.client.get(self.url).context["booked"]], ["Booked booth"])

    def test_booked_booths_are_ordered_by_event_start(self):
        now = timezone.now()
        later = make_event(self.organizer, self.venue, title="Later", slug="later",
                           start_at=now + timedelta(days=9), end_at=now + timedelta(days=9, hours=3))
        self.apply(self.make_tier(later, name="Later booth"))
        self.apply(self.make_tier(self.event, name="Sooner booth"))
        names = [a.booth_tier.name for a in self.client.get(self.url).context["booked"]]
        self.assertEqual(names, ["Sooner booth", "Later booth"])

    def test_recent_applications_show_status_and_notes_newest_first_capped_at_five(self):
        for i in range(7):
            self.apply(self.make_tier(self.event, name=f"Tier {i}"), status="REJECTED",
                       organizer_notes=f"Note {i}")
        recent = list(self.client.get(self.url).context["recent"])
        self.assertEqual(len(recent), 5)
        self.assertEqual(recent[0].booth_tier.name, "Tier 6")
        self.assertContains(self.client.get(self.url), "Note 6")

    def test_document_summary_counts_each_state(self):
        verified = PermitType.objects.create(code="V1", name="Health card", issuing_office="CHD",
                                             scope="VENDOR", trigger_rule="ALWAYS", description="")
        pending = PermitType.objects.create(code="V2", name="Sanitary", issuing_office="CHD",
                                            scope="VENDOR", trigger_rule="ALWAYS", description="")
        expired = PermitType.objects.create(code="V3", name="Fire", issuing_office="BFP",
                                            scope="VENDOR", trigger_rule="ALWAYS", description="")
        PermitType.objects.create(code="V4", name="Missing one", issuing_office="X",
                                  scope="VENDOR", trigger_rule="ALWAYS", description="")
        PermitType.objects.create(code="E1", name="Event only", issuing_office="X",
                                  scope="EVENT", trigger_rule="ALWAYS", description="")
        for permit, status in ((verified, "VERIFIED"), (pending, "PENDING"), (expired, "EXPIRED")):
            VendorCompliance.objects.create(vendor=self.vendor, permit_type=permit, status=status,
                                            document="permits/vendors/x.pdf")
        summary = dict(self.client.get(self.url).context["documents"])
        self.assertEqual(summary, {"Verified": 1, "Awaiting verification": 1,
                                   "Expired or expires before the event": 1, "Not uploaded": 1})

    def test_other_vendors_documents_do_not_count(self):
        permit = PermitType.objects.create(code="V1", name="Health card", issuing_office="CHD",
                                           scope="VENDOR", trigger_rule="ALWAYS", description="")
        VendorCompliance.objects.create(vendor=self.other_vendor(), permit_type=permit, status="VERIFIED",
                                        document="permits/vendors/x.pdf")
        self.assertEqual(dict(self.client.get(self.url).context["documents"])["Not uploaded"], 1)

    def test_query_count_is_fixed(self):
        for i in range(4):
            self.apply(self.make_tier(self.event, name=f"Tier {i}"))
        with self.assertNumQueries(7):  # session, user, tiles, booked, recent, documents, permit types
            self.client.get(self.url)


class OrganizerDashboardTests(EventTestBase):
    def setUp(self):
        self.url = reverse("dashboards:organizer")
        self.event = make_event(self.organizer, self.venue, title="Night Market", slug="night-market")
        self.client.force_login(self.organizer)

    def user(self, name, role):
        return User.objects.create_user(name, password="pw-12345-test", role=role)

    def tier(self, event=None, name="Dry goods", slots_total=5):
        return BoothTier.objects.create(
            event=event or self.event, name=name, booth_category="DRY_GOODS",
            max_width_m=2, max_depth_m=2, power_watts=0, fee=500, slots_total=slots_total,
        )

    def role(self, event=None, title="Acoustic set", slots_total=2):
        return GigRole.objects.create(
            event=event or self.event, title=title, role_type="ENTERTAINMENT", slots_total=slots_total,
        )

    def row(self, event=None):
        events = self.client.get(self.url).context["events"]
        wanted = (event or self.event).pk
        return next(e for e in events if e.pk == wanted)

    def test_empty_state_and_zero_tiles(self):
        RSVP.objects.all().delete()
        Event.objects.all().delete()
        response = self.client.get(self.url)
        self.assertContains(response, "No upcoming events")
        self.assertEqual([count for _, count in response.context["tiles"]], [0, 0, 0, 0])

    def test_rsvp_numbers_sum_party_sizes_of_going_only(self):
        for i, (status, size) in enumerate((("GOING", 3), ("GOING", 2), ("INTERESTED", 9), ("SAVED", 4))):
            RSVP.objects.create(event=self.event, user=self.user(f"a{i}", "ATTENDEE"), status=status, party_size=size)
        row = self.row()
        self.assertEqual((row.going, row.interested), (5, 1))

    def test_booth_numbers(self):
        first, second = self.tier(name="A", slots_total=3), self.tier(name="B", slots_total=2)
        for i, (tier, status) in enumerate(((first, "APPROVED"), (first, "PENDING"), (second, "PENDING"),
                                            (second, "REJECTED"), (second, "WITHDRAWN"))):
            BoothApplication.objects.create(booth_tier=tier, vendor=self.user(f"v{i}", "VENDOR"),
                                            product_description="x", status=status)
        row = self.row()
        self.assertEqual((row.booth_slots, row.booth_approved, row.booth_pending), (5, 1, 2))

    def test_gig_numbers_and_open_positions(self):
        first, second = self.role(title="A", slots_total=2), self.role(title="B", slots_total=1)
        for i, (role, status) in enumerate(((first, "APPROVED"), (second, "APPROVED"), (first, "PENDING"),
                                            (first, "WAITLISTED"))):
            GigApplication.objects.create(gig_role=role, applicant=self.user(f"p{i}", "PERFORMER"), status=status)
        row = self.row()
        self.assertEqual((row.gig_slots, row.gig_approved, row.gig_pending, row.gig_open), (3, 2, 1, 1))

    def test_permit_completion_rate(self):
        types = PermitType.objects.filter(scope="EVENT").order_by("code")
        for permit_type, status in zip(types, ("APPROVED", "SUBMITTED", "REQUIRED")):
            EventPermit.objects.create(event=self.event, permit_type=permit_type, status=status)
        row = self.row()
        self.assertEqual((row.permit_total, row.permit_done, row.permit_percent), (3, 1, 33))
        self.assertContains(self.client.get(self.url), "33%")

    def test_event_without_permits_has_no_percentage(self):
        row = self.row()
        self.assertEqual((row.permit_total, row.permit_percent), (0, None))
        self.assertContains(self.client.get(self.url), "None needed")

    def test_tiles_add_up_across_events(self):
        other = make_event(self.organizer, self.venue, title="Second", slug="second")
        RSVP.objects.create(event=self.event, user=self.user("a1", "ATTENDEE"), status="GOING", party_size=4)
        RSVP.objects.create(event=other, user=self.user("a2", "ATTENDEE"), status="GOING", party_size=2)
        BoothApplication.objects.create(booth_tier=self.tier(), vendor=self.user("v1", "VENDOR"),
                                        product_description="x", status="PENDING")
        GigApplication.objects.create(gig_role=self.role(other, "R"), applicant=self.user("p1", "PERFORMER"),
                                      status="PENDING")
        EventPermit.objects.create(event=self.event, permit_type=PermitType.objects.filter(scope="EVENT").first(),
                                   status="REQUIRED")
        tiles = dict(self.client.get(self.url).context["tiles"])
        self.assertEqual(tiles, {"Upcoming events": 2, "People going": 6, "To review": 2, "Permits outstanding": 1})

    def test_only_my_upcoming_non_cancelled_events_are_listed(self):
        past = timezone.now() - timedelta(days=2)
        make_event(self.organizer, self.venue, title="Old one", slug="old-one",
                   start_at=past, end_at=past + timedelta(hours=3))
        make_event(self.organizer, self.venue, title="Cancelled one", slug="cancelled-one", status="CANCELLED")
        make_event(self.organizer, self.venue, title="Draft one", slug="draft-one", status="DRAFT")
        rival = self.user("org2", "ORGANIZER")
        make_event(rival, self.venue, title="Rival event", slug="rival-event")
        titles = sorted(e.title for e in self.client.get(self.url).context["events"])
        self.assertEqual(titles, ["Draft one", "Night Market"])

    def test_other_organizers_applications_do_not_leak_in(self):
        rival = self.user("org2", "ORGANIZER")
        rival_event = make_event(rival, self.venue, title="Rival event", slug="rival-event")
        BoothApplication.objects.create(booth_tier=self.tier(rival_event), vendor=self.user("v1", "VENDOR"),
                                        product_description="x", status="PENDING")
        self.assertEqual(self.row().booth_pending, 0)

    def test_events_are_ordered_soonest_first(self):
        later = make_event(self.organizer, self.venue, title="Later", slug="later",
                           start_at=timezone.now() + timedelta(days=9), end_at=timezone.now() + timedelta(days=9, hours=3))
        titles = [e.title for e in self.client.get(self.url).context["events"]]
        self.assertEqual(titles, ["Night Market", "Later"])

    def test_page_links_to_each_management_screen(self):
        response = self.client.get(self.url)
        for name in ("vendors:event_applications", "gigs:event_applications", "permits:event_permits"):
            self.assertContains(response, reverse(name, args=[self.event.slug]))

    def test_query_count_is_fixed(self):
        for i in range(3):
            event = make_event(self.organizer, self.venue, title=f"E{i}", slug=f"e{i}")
            self.tier(event, name=f"T{i}")
            self.role(event, title=f"R{i}")
        with self.assertNumQueries(9):  # session, user, events, rsvps, tiers, booth apps, roles, gig apps, permits
            self.client.get(self.url)


class DashboardNavLinkTests(EventTestBase):
    def test_anonymous_visitors_do_not_see_the_link(self):
        self.assertNotContains(self.client.get(reverse("home:home")), ">Dashboard<")

    def test_every_role_sees_it_and_it_points_to_the_dashboard_router(self):
        performer = User.objects.create_user("perf", password="pw-12345-test", role="PERFORMER")
        vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")
        for user in (self.organizer, self.attendee, performer, vendor):
            with self.subTest(role=user.role):
                self.client.force_login(user)
                response = self.client.get(reverse("home:home"))
                self.assertContains(response, f'<a href="{reverse("dashboards:home")}">Dashboard</a>')