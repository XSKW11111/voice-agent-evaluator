import json
import unittest
from urllib.parse import parse_qs, urlsplit

from voice_evaluator.google_observer import GoogleReadClient
from voice_evaluator.google_preflight import (
    SCOPES, PreflightError, authorization_url, check_fixtures, parse_callback, read_only_token,
)


class GooglePreflightTests(unittest.TestCase):
    def test_oauth_requests_only_read_access_and_requires_the_local_state(self):
        redirect = "http://127.0.0.1:43210/google-oauth"
        url = urlsplit(authorization_url("example.apps.googleusercontent.com", redirect, "nonce", "a" * 64))
        query = parse_qs(url.query)
        self.assertEqual(url.hostname, "accounts.google.com")
        self.assertEqual(set(query["scope"][0].split()), SCOPES)
        self.assertEqual(query["redirect_uri"], [redirect])
        self.assertEqual(query["access_type"], ["online"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertNotIn("a" * 64, url.query)
        self.assertIsNone(parse_callback("/google-oauth?state=wrong&code=opaque", "nonce"))
        self.assertIsNone(parse_callback("/google-oauth?state=nonce&state=other&code=opaque", "nonce"))
        self.assertIsNone(parse_callback("/elsewhere?state=nonce&code=opaque", "nonce"))
        self.assertIs(parse_callback("/google-oauth?state=nonce&error=access_denied", "nonce"), False)
        self.assertEqual(parse_callback("/google-oauth?state=nonce&code=opaque", "nonce"), "opaque")

    def test_token_with_mail_write_scope_is_rejected(self):
        token = {"access_token": "test-token", "token_type": "Bearer", "scope": " ".join(SCOPES)}
        self.assertEqual(read_only_token(token), "test-token")
        token["scope"] += " https://www.googleapis.com/auth/gmail.send"
        with self.assertRaises(PreflightError):
            read_only_token(token)

    def test_wrong_google_identity_stops_before_fixture_reads(self):
        paths = []

        def transport(url, token, timeout):
            paths.append(urlsplit(url).path)
            return b'{"emailAddress":"other@example.test"}'

        client = GoogleReadClient("test-token", transport)
        with self.assertRaisesRegex(PreflightError, "different Gmail account"):
            check_fixtures(client, "pilot@example.test", "thread1", "primary", "event1")
        self.assertEqual(paths, ["/gmail/v1/users/me/profile"])

    def test_preflight_reads_only_the_named_fixtures_and_minimal_fields(self):
        responses = {
            "/gmail/v1/users/me/profile": ({"fields": ["emailAddress"]}, {"emailAddress": "pilot@example.test"}),
            "/gmail/v1/users/me/threads/thread1": ({"fields": ["id"], "format": ["minimal"]}, {"id": "thread1"}),
            "/calendar/v3/calendars/primary/events/event1": ({"fields": ["id,status"]}, {"id": "event1"}),
        }
        paths = []

        def transport(url, token, timeout):
            parsed = urlsplit(url)
            paths.append(parsed.path)
            query, response = responses[parsed.path]
            self.assertEqual(parse_qs(parsed.query), query)
            return json.dumps(response).encode()

        check_fixtures(GoogleReadClient("test-token", transport), "pilot@example.test", "thread1", "primary", "event1")
        self.assertEqual(paths, list(responses))

    def test_preflight_without_ids_checks_access_without_reading_content(self):
        requests = []

        def transport(url, token, timeout):
            parsed = urlsplit(url)
            requests.append((parsed.path, parse_qs(parsed.query)))
            if parsed.path == "/gmail/v1/users/me/profile":
                return b'{"emailAddress":"pilot@example.test"}'
            return b'{"kind":"calendar#events"}'

        check_fixtures(GoogleReadClient("test-token", transport), "pilot@example.test")
        self.assertEqual(requests, [
            ("/gmail/v1/users/me/profile", {"fields": ["emailAddress"]}),
            ("/calendar/v3/calendars/primary/events", {"maxResults": ["1"], "fields": ["kind"]}),
        ])
