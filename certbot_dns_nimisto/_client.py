"""Nimisto API client for ACME DNS-01 challenges."""

# `str | None` in an annotation is evaluated at import time before Python 3.10,
# so without this the plugin fails to load on 3.9 - a version the package
# metadata advertises - and certbot tells the user our plugin is broken.
from __future__ import annotations

import logging
import time

import requests

logger = logging.getLogger(__name__)

# requests applies no timeout of its own. This plugin's usual home is an
# unattended `certbot renew`, where a half-open connection would hang until the
# certificate expires.
DEFAULT_TIMEOUT = 30

# One certificate costs a handful of requests, which no budget objects to. A
# `certbot renew` across a host full of certificates is what runs into one, and
# that is precisely the run nobody is watching: it fails at three in the morning
# on whichever certificate happened to be in the way.
#
# Retry-After is honoured as a lower bound. It is the right number from a
# current deployment, but the value used to understate the wait, and a renewal
# is worth a few more seconds either way.
INITIAL_RATE_LIMIT_BACKOFF = 2
MAX_RATE_LIMIT_BACKOFF = 60
MAX_RATE_LIMIT_WAIT = 180


class NimistoClient:
    """Nimisto API client for creating and removing TXT records."""

    def __init__(
        self,
        token: str,
        api_url: str,
        timeout: int = DEFAULT_TIMEOUT,
    ) -> None:
        self.token = token
        self.api_url = api_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "certbot-dns-nimisto",
            }
        )

    def add_txt_record(self, record_name: str, record_value: str) -> None:
        """Create a TXT record for the ACME challenge."""
        zone_id, sub = self._find_zone(record_name)
        self._create_record(zone_id, sub, record_value)

    def del_txt_record(self, record_name: str, record_value: str) -> None:
        """Delete the TXT record matching the exact value."""
        zone_id, sub = self._find_zone(record_name)
        record_id = self._find_record(zone_id, sub, record_value)
        if record_id:
            self._delete_record(zone_id, record_id)
        else:
            logger.debug("TXT record not found (may have been cleaned up already)")

    def _find_zone(self, domain: str) -> tuple[str, str]:
        """Find zone ID by iterating subdomains.

        Returns (zone_id, subdomain_part).
        """
        domain = domain.rstrip(".")
        parts = domain.split(".")

        for i in range(len(parts)):
            candidate = ".".join(parts[i:])
            if "." not in candidate:
                break

            resp = self._request("GET", f"/zones?search={candidate}&per_page=100")
            zones = resp.get("data", [])

            for zone in zones:
                if zone["name"] == candidate:
                    sub = ".".join(parts[:i]) if i > 0 else parts[0]
                    return zone["id"], sub

        raise Exception(
            f"Zone not found for {domain}. "
            "Make sure the domain is configured in your Nimisto account."
        )

    def _create_record(self, zone_id: str, name: str, content: str) -> None:
        """Create a TXT record."""
        self._request(
            "POST",
            f"/zones/{zone_id}/records",
            json={"name": name, "type": "TXT", "content": content, "ttl": 120},
        )
        logger.debug("Created TXT record %s = %s", name, content)

    def _find_record(self, zone_id: str, name: str, content: str) -> str | None:
        """Find a TXT record by name and exact content value."""
        resp = self._request("GET", f"/zones/{zone_id}/records?type=TXT&name={name}")
        records = resp.get("data", [])

        for record in records:
            # Check fields.value (clean) or strip quotes from content
            value = None
            fields = record.get("fields", {})
            if fields and "value" in fields:
                value = fields["value"]
            else:
                raw = record.get("content", "")
                if raw.startswith('"') and raw.endswith('"'):
                    value = raw[1:-1]
                else:
                    value = raw

            if value == content:
                return record["id"]

        return None

    def _delete_record(self, zone_id: str, record_id: str) -> None:
        """Delete a record."""
        # Routed through _request so a 403, 404 or 429 raises instead of being
        # discarded: the response used to be dropped and the line below then
        # claimed a deletion that never happened, leaving challenge records in
        # the user's zone.
        self._request("DELETE", f"/zones/{zone_id}/records/{record_id}")
        logger.debug("Deleted record %s", record_id)

    def _request(self, method: str, path: str, **kwargs) -> dict:
        """Make an API request and return parsed response.

        A 429 is waited out rather than reported. It is retried for every
        method: the budget is checked before the request is executed, so a
        refused write had no effect and replaying it cannot apply anything
        twice.
        """
        url = f"{self.api_url}{path}"
        kwargs.setdefault("timeout", self.timeout)

        waited = 0
        backoff = INITIAL_RATE_LIMIT_BACKOFF

        while True:
            resp = self.session.request(method, url, **kwargs, verify=True)

            if resp.status_code != 429:
                break

            wait = max(self._retry_after(resp), backoff)
            if waited + wait > MAX_RATE_LIMIT_WAIT:
                break

            logger.info("Rate limited by the API, waiting %ds", wait)
            time.sleep(wait)
            waited += wait
            backoff = min(backoff * 2, MAX_RATE_LIMIT_BACKOFF)

        if resp.status_code == 204:
            return {}

        try:
            data = resp.json()
        except ValueError:
            resp.raise_for_status()
            return {}

        if resp.status_code >= 400:
            error = data.get("error", {})
            message = error.get("message", f"HTTP {resp.status_code}")
            raise Exception(f"Nimisto API error: {message}")

        return data

    @staticmethod
    def _retry_after(resp: requests.Response) -> int:
        """Seconds the response asks the caller to wait, 0 when it does not say.

        Retry-After may also be an HTTP date by RFC 9110. This API sends
        seconds; a date form is left to the backoff rather than parsed, because
        guessing wrong about a date is worse than waiting a known interval.
        """
        try:
            return max(0, int(resp.headers.get("Retry-After", "")))
        except (TypeError, ValueError):
            return 0
