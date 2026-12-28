"""Nimisto DNS Authenticator for Certbot."""

import logging

from certbot import errors
from certbot.plugins import dns_common

from certbot_dns_nimisto._client import NimistoClient

logger = logging.getLogger(__name__)


class Authenticator(dns_common.DNSAuthenticator):
    """DNS Authenticator for Nimisto.

    This plugin automates the dns-01 challenge by creating and removing
    TXT records using the Nimisto API.
    """

    description = (
        "Obtain certificates using a DNS TXT record "
        "(if you are using Nimisto for DNS hosting)."
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.credentials = None

    @classmethod
    def add_parser_arguments(cls, add, default_propagation_seconds=60):
        super().add_parser_arguments(add, default_propagation_seconds)
        add("credentials", help="Nimisto credentials INI file.")

    def more_info(self):
        return (
            "This plugin configures a DNS TXT record to respond to a "
            "dns-01 challenge using the Nimisto API."
        )

    def _setup_credentials(self):
        self.credentials = self._configure_credentials(
            "credentials",
            "Nimisto credentials INI file",
            required_variables={
                "token": "API token for Nimisto (nim_...)",
                "api_url": "API base URL of your panel (https://api.<your panel>/v1)",
            },
        )

    def _perform(self, domain, validation_name, validation):
        try:
            self._get_client().add_txt_record(validation_name, validation)
        except Exception as e:
            raise errors.PluginError(f"Failed to add TXT record: {e}")

    def _cleanup(self, domain, validation_name, validation):
        try:
            self._get_client().del_txt_record(validation_name, validation)
        except Exception as e:
            logger.warning("Failed to remove TXT record: %s", e)

    def _get_client(self):
        return NimistoClient(self.credentials.conf("token"), self.credentials.conf("api_url"))
