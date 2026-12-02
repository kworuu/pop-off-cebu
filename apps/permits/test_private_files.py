import os
import shutil
import tempfile
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import SimpleTestCase, override_settings
from django.urls import Resolver404, resolve, reverse

from apps.events.tests import EventTestBase, make_event
from config import settings as project_settings

from .models import EventPermit, PermitType, VendorCompliance
from .services import generate_event_permits

User = get_user_model()

PDF_BYTES = b"%PDF-1.4 private test file"


class PrivateFileTestBase(EventTestBase):
    def setUp(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        media = override_settings(MEDIA_ROOT=tmp)
        media.enable()
        self.addCleanup(media.disable)

        self.vendor = User.objects.create_user("ven", password="pw-12345-test", role="VENDOR")
        self.rival = User.objects.create_user("ven2", password="pw-12345-test", role="VENDOR")
        self.staff = User.objects.create_user("staff", password="pw-12345-test", role="ATTENDEE", is_staff=True)

        self.vendor_permit_type = PermitType.objects.create(
            code="HEALTH", name="Health card", issuing_office="CHD", scope="VENDOR",
            trigger_rule="ALWAYS", description="",
        )
        self.record = VendorCompliance.objects.create(vendor=self.vendor, permit_type=self.vendor_permit_type)
        self.record.document.save("abc123.pdf", ContentFile(PDF_BYTES))

        self.event = make_event(self.organizer, self.venue)
        generate_event_permits(self.event)
        self.permit = EventPermit.objects.filter(event=self.event).order_by("pk").first()
        self.permit.document.save("def456.pdf", ContentFile(PDF_BYTES))

        self.vendor_url = reverse("permits:vendor_document_file", args=[self.record.pk])
        self.event_url = reverse("permits:event_permit_file", args=[self.permit.pk])

    def body(self, response):
        return b"".join(response.streaming_content)


class VendorDocumentDownloadTests(PrivateFileTestBase):
    def test_owner_can_open_the_file(self):
        self.client.force_login(self.vendor)
        response = self.client.get(self.vendor_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.body(response), PDF_BYTES)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertIn("inline", response["Content-Disposition"])
        self.assertIn("HEALTH-ven.pdf", response["Content-Disposition"])
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")

    def test_staff_can_open_any_vendors_file(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.vendor_url).status_code, 200)

    def test_everyone_else_gets_a_404(self):
        for name, user in (("rival vendor", self.rival), ("organizer", self.organizer), ("attendee", self.attendee)):
            with self.subTest(user=name):
                self.client.force_login(user)
                self.assertEqual(self.client.get(self.vendor_url).status_code, 404)

    def test_anonymous_is_sent_to_login(self):
        response = self.client.get(self.vendor_url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.url)

    def test_record_without_a_file_is_a_404(self):
        empty = VendorCompliance.objects.create(
            vendor=self.vendor, permit_type=PermitType.objects.create(
                code="FIRE", name="Fire", issuing_office="BFP", scope="VENDOR", trigger_rule="ALWAYS", description=""),
        )
        self.client.force_login(self.vendor)
        self.assertEqual(self.client.get(reverse("permits:vendor_document_file", args=[empty.pk])).status_code, 404)

    def test_file_missing_on_disk_is_a_404(self):
        os.remove(self.record.document.path)
        self.client.force_login(self.vendor)
        self.assertEqual(self.client.get(self.vendor_url).status_code, 404)

    def test_unknown_id_is_a_404(self):
        self.client.force_login(self.vendor)
        self.assertEqual(self.client.get(reverse("permits:vendor_document_file", args=[99999])).status_code, 404)


class EventPermitDownloadTests(PrivateFileTestBase):
    def test_owning_organizer_can_open_the_file(self):
        self.client.force_login(self.organizer)
        response = self.client.get(self.event_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.body(response), PDF_BYTES)
        self.assertIn("inline", response["Content-Disposition"])
        self.assertIn(self.event.slug, response["Content-Disposition"])

    def test_staff_can_open_it(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.event_url).status_code, 200)

    def test_other_organizers_vendors_and_attendees_get_a_404(self):
        other = User.objects.create_user("org2", password="pw-12345-test", role="ORGANIZER")
        for name, user in (("other organizer", other), ("vendor", self.vendor), ("attendee", self.attendee)):
            with self.subTest(user=name):
                self.client.force_login(user)
                self.assertEqual(self.client.get(self.event_url).status_code, 404)

    def test_anonymous_is_sent_to_login(self):
        response = self.client.get(self.event_url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.url)

    def test_permit_without_a_file_is_a_404(self):
        bare = EventPermit.objects.create(event=self.event, permit_type=PermitType.objects.get(code="FOOD_T"))
        self.client.force_login(self.organizer)
        self.assertEqual(self.client.get(reverse("permits:event_permit_file", args=[bare.pk])).status_code, 404)


class PrivateFileLinkTests(PrivateFileTestBase):
    """Pages link to the protected views, never to a public media path."""

    def test_checklist_and_edit_pages_use_the_protected_link(self):
        self.client.force_login(self.organizer)
        for url in (reverse("permits:event_permits", args=[self.event.slug]),
                    reverse("permits:event_permit_edit", args=[self.event.slug, self.permit.pk])):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, self.event_url)
                self.assertNotContains(response, "/media/")

    def test_my_documents_links_the_vendors_own_file(self):
        self.client.force_login(self.vendor)
        response = self.client.get(reverse("permits:my_documents"))
        self.assertContains(response, self.vendor_url)
        self.assertNotContains(response, "/media/")

    def test_my_documents_has_no_view_link_before_an_upload(self):
        self.client.force_login(self.rival)
        response = self.client.get(reverse("permits:my_documents"))
        self.assertNotContains(response, "files/vendor/")


class AdminFileLinkTests(PrivateFileTestBase):
    def setUp(self):
        super().setUp()
        self.admin_user = User.objects.create_superuser("root", "root@example.com", "pw-12345-test")
        self.client.force_login(self.admin_user)

    def test_vendor_document_page_links_the_protected_view(self):
        response = self.client.get(reverse("admin:permits_vendorcompliance_change", args=[self.record.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.vendor_url)
        self.assertNotContains(response, "/media/permits")

    def test_event_permit_page_links_the_protected_view(self):
        response = self.client.get(reverse("admin:permits_eventpermit_change", args=[self.permit.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.event_url)
        self.assertNotContains(response, "/media/permits")

    def test_record_without_a_file_says_so(self):
        empty = VendorCompliance.objects.create(vendor=self.rival, permit_type=self.vendor_permit_type)
        response = self.client.get(reverse("admin:permits_vendorcompliance_change", args=[empty.pk]))
        self.assertContains(response, "No file")


@skipUnless(project_settings.DEBUG, "the /media/ route only exists when DEBUG is on")
class MediaRouteTests(SimpleTestCase):
    def test_public_uploads_are_still_served(self):
        for path in ("/media/profiles/photo.png", "/media/events/covers/cover.jpg"):
            with self.subTest(path=path):
                self.assertEqual(resolve(path).func.__name__, "serve")

    def test_nothing_under_permits_is_served(self):
        for path in ("/media/permits/vendors/abc.pdf", "/media/permits/events/def.pdf", "/media/permits/"):
            with self.subTest(path=path):
                with self.assertRaises(Resolver404):
                    resolve(path)