"""Tests for Nimisto API client."""

import json
import unittest
from unittest.mock import MagicMock, patch

from certbot_dns_nimisto._client import NimistoClient


class TestNimistoClient(unittest.TestCase):
    def setUp(self):
        self.client = NimistoClient("nim_testtoken", "https://api.example.com/v1")

    @patch("certbot_dns_nimisto._client.requests.Session")
    def test_find_zone(self, mock_session_cls):
        mock_session = MagicMock()
        self.client.session = mock_session

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "status": "success",
            "data": [
                {
                    "id": "abc123",
                    "name": "example.com",
                    "type": "master",
                    "status": "active",
                }
            ],
        }
        mock_session.request.return_value = mock_resp

        zone_id, sub = self.client._find_zone("_acme-challenge.sub.example.com")
        self.assertEqual(zone_id, "abc123")
        self.assertEqual(sub, "_acme-challenge.sub")

    @patch("certbot_dns_nimisto._client.requests.Session")
    def test_find_zone_not_found(self, mock_session_cls):
        mock_session = MagicMock()
        self.client.session = mock_session

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"status": "success", "data": []}
        mock_session.request.return_value = mock_resp

        with self.assertRaises(Exception) as ctx:
            self.client._find_zone("nonexistent.com")
        self.assertIn("Zone not found", str(ctx.exception))

    @patch("certbot_dns_nimisto._client.requests.Session")
    def test_find_record_by_fields_value(self, mock_session_cls):
        mock_session = MagicMock()
        self.client.session = mock_session

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "status": "success",
            "data": [
                {
                    "id": "rec1",
                    "name": "_acme-challenge",
                    "type": "TXT",
                    "content": '"challenge-token"',
                    "ttl": 120,
                    "fields": {"value": "challenge-token"},
                },
                {
                    "id": "rec2",
                    "name": "_acme-challenge",
                    "type": "TXT",
                    "content": '"other-token"',
                    "ttl": 120,
                    "fields": {"value": "other-token"},
                },
            ],
        }
        mock_session.request.return_value = mock_resp

        record_id = self.client._find_record("abc123", "_acme-challenge", "challenge-token")
        self.assertEqual(record_id, "rec1")

    @patch("certbot_dns_nimisto._client.requests.Session")
    def test_find_record_not_found(self, mock_session_cls):
        mock_session = MagicMock()
        self.client.session = mock_session

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"status": "success", "data": []}
        mock_session.request.return_value = mock_resp

        record_id = self.client._find_record("abc123", "_acme-challenge", "token")
        self.assertIsNone(record_id)


if __name__ == "__main__":
    unittest.main()


class TestRateLimitHandling(unittest.TestCase):
    """A `certbot renew` across many certificates is what meets the budget, and
    it is exactly the run nobody is watching."""

    def setUp(self):
        self.client = NimistoClient("nim_testtoken", "https://api.example.com/v1")

    @staticmethod
    def _response(status, headers=None, payload=None):
        resp = MagicMock()
        resp.status_code = status
        resp.headers = headers or {}
        resp.json.return_value = payload if payload is not None else {}
        return resp

    def _run(self, responses):
        """Drive _request through a scripted sequence, recording the waits."""
        session = MagicMock()
        session.request.side_effect = responses
        self.client.session = session

        slept = []
        with patch("certbot_dns_nimisto._client.time.sleep", slept.append):
            try:
                result = self.client._request("GET", "/zones")
            except Exception as err:  # noqa: BLE001 - the test inspects it
                result = err

        return result, slept, session

    def test_rate_limited_request_is_retried(self):
        result, _, session = self._run([
            self._response(429, {"Retry-After": "5"}),
            self._response(200, payload={"data": []}),
        ])

        self.assertEqual(result, {"data": []})
        self.assertEqual(session.request.call_count, 2)

    def test_wait_grows_beyond_the_advertised_retry_after(self):
        """Retry-After is a lower bound.

        An installation that has not been updated advertises a wait shorter
        than the one it will honour, and a client that takes it literally
        retries into the same refusal until the renewal fails.
        """
        _, slept, _ = self._run([
            self._response(429, {"Retry-After": "1"}),
            self._response(429, {"Retry-After": "1"}),
            self._response(429, {"Retry-After": "1"}),
            self._response(200, payload={"data": []}),
        ])

        self.assertEqual(slept, [2, 4, 8])

    def test_a_longer_retry_after_is_honoured(self):
        _, slept, _ = self._run([
            self._response(429, {"Retry-After": "45"}),
            self._response(200, payload={"data": []}),
        ])

        self.assertEqual(slept, [45])

    def test_retrying_stops_at_the_wait_budget(self):
        result, slept, _ = self._run(
            [self._response(429, {"Retry-After": "1"},
                            {"error": {"message": "Too many requests."}})] * 40
        )

        self.assertIsInstance(result, Exception)
        self.assertIn("Too many requests.", str(result))
        self.assertLessEqual(sum(slept), 180)
