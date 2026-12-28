"""Tests for the credentials the authenticator asks for."""

import os
import tempfile
import unittest
from unittest.mock import MagicMock

from certbot import errors
from certbot_dns_nimisto.dns_nimisto import Authenticator


class TestCredentials(unittest.TestCase):
    def _setup(self, body):
        with tempfile.NamedTemporaryFile("w", suffix=".ini", delete=False) as ini:
            ini.write(body)
        self.addCleanup(os.unlink, ini.name)
        config = MagicMock(dns_nimisto_credentials=ini.name)
        authenticator = Authenticator(config, "dns-nimisto")
        authenticator._setup_credentials()
        return authenticator

    def test_the_api_url_is_required(self):
        with self.assertRaisesRegex(errors.PluginError, "dns_nimisto_api_url"):
            self._setup("dns_nimisto_token = nim_x\n")

    def test_the_client_talks_to_the_configured_url(self):
        authenticator = self._setup(
            "dns_nimisto_token = nim_x\n"
            "dns_nimisto_api_url = https://api.example.com/v1/\n"
        )
        self.assertEqual(authenticator._get_client().api_url, "https://api.example.com/v1")


if __name__ == "__main__":
    unittest.main()
