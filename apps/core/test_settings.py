import os
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase

from config.settings import env_bool, env_list


class EnvHelperTests(SimpleTestCase):
    def test_env_bool_reads_truthy_words_in_any_case(self):
        for value in ("1", "true", "TRUE", " yes ", "On"):
            with self.subTest(value=value), mock.patch.dict(os.environ, {"FLAG": value}):
                self.assertTrue(env_bool("FLAG"))

    def test_env_bool_treats_everything_else_as_false(self):
        for value in ("0", "false", "no", "off", "", "maybe"):
            with self.subTest(value=value), mock.patch.dict(os.environ, {"FLAG": value}):
                self.assertFalse(env_bool("FLAG", default=True))

    def test_env_bool_uses_the_default_when_unset(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertTrue(env_bool("FLAG", default=True))
            self.assertFalse(env_bool("FLAG"))

    def test_env_list_splits_and_trims(self):
        with mock.patch.dict(os.environ, {"HOSTS": " a.com, b.com ,, c.com "}):
            self.assertEqual(env_list("HOSTS"), ["a.com", "b.com", "c.com"])

    def test_env_list_is_empty_when_unset(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(env_list("HOSTS"), [])


class SecretKeyTests(SimpleTestCase):
    def test_the_old_committed_key_is_gone(self):
        self.assertNotIn("lstcr1", settings.SECRET_KEY)
        self.assertTrue(settings.SECRET_KEY)