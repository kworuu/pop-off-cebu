from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import UserSettings

User = get_user_model()


class SettingsPreferencesTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("att", password="pw-12345-test", role="ATTENDEE")
        self.url = reverse("user_settings:settings")
        self.client.force_login(self.user)

    def test_requires_login(self):
        self.client.logout()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.url)

    def test_email_notifications_checkbox_is_not_offered(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "email_notifications")
        self.assertContains(response, "public_profile")

    def test_saving_preferences_updates_public_profile(self):
        response = self.client.post(self.url, {"action": "preferences", "public_profile": "on"})
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.assertTrue(UserSettings.objects.get(user=self.user).public_profile)
        self.client.post(self.url, {"action": "preferences"})
        self.assertFalse(UserSettings.objects.get(user=self.user).public_profile)

    def test_saving_preferences_leaves_email_notifications_alone(self):
        UserSettings.objects.create(user=self.user, email_notifications=True)
        self.client.post(self.url, {"action": "preferences", "public_profile": "on"})
        self.assertTrue(UserSettings.objects.get(user=self.user).email_notifications)