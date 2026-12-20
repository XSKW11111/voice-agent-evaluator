"""Authorize read-only Google access and optionally verify specific fixtures."""

import argparse
import base64
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import secrets
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, build_opener
import webbrowser

from .google_observer import (
    GoogleReadClient, UnknownGoogleEvidence, _NoRedirect, address, calendar_events_path, provider_id,
    urllib_google_get,
)


AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPES = frozenset((
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.events.owned.readonly",
))
CALLBACK = "/google-oauth"
MAX_TOKEN_RESPONSE = 64 * 1024


class PreflightError(Exception):
    """A safe diagnostic for a failed sign-in or fixture read."""


def desktop_credentials(path):
    try:
        installed = json.loads(path.read_bytes())["installed"]
        client_id, client_secret = installed["client_id"], installed["client_secret"]
    except (OSError, KeyError, TypeError, ValueError):
        raise PreflightError("cannot read Google Desktop app client credentials") from None
    if (not isinstance(client_id, str) or not client_id.endswith(".apps.googleusercontent.com")
            or not isinstance(client_secret, str) or not client_secret):
        raise PreflightError("expected credentials for a Google Desktop app OAuth client")
    return client_id, client_secret


def authorization_url(client_id, redirect_uri, state, verifier):
    challenge = base64.urlsafe_b64encode(sha256(verifier.encode("ascii")).digest()).decode("ascii")
    return AUTH_URL + "?" + urlencode({
        "client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code",
        "scope": " ".join(sorted(SCOPES)), "access_type": "online", "prompt": "select_account",
        "state": state, "code_challenge_method": "S256", "code_challenge": challenge.rstrip("="),
    })


def parse_callback(path, state):
    parsed = urlsplit(path)
    if parsed.scheme or parsed.netloc or parsed.path != CALLBACK or len(parsed.query) > 8192:
        return None
    try:
        values = parse_qs(parsed.query, max_num_fields=16)
    except ValueError:
        return None
    states = values.get("state", [])
    if len(states) != 1 or not secrets.compare_digest(states[0].encode(), state.encode()):
        return None
    codes = values.get("code", [])
    if "error" in values or len(codes) != 1 or not codes[0].strip():
        return False
    return codes[0]


def get_authorization_code(client_id, verifier, *, open_browser=webbrowser.open, timeout=180):
    state = secrets.token_urlsafe(32)
    outcome = None

    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, format, *args):
            pass

        def do_GET(self):
            nonlocal outcome
            try:
                result = parse_callback(self.path, state)
            except ValueError:
                result = None
            if result is not None:
                outcome = result
            response = (b"Return to the terminal to see the preflight result." if result is not None
                        else b"Invalid OAuth callback.")
            self.send_response(200 if result is not None else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        redirect_uri = f"http://127.0.0.1:{server.server_port}{CALLBACK}"
        if not open_browser(authorization_url(client_id, redirect_uri, state, verifier)):
            raise PreflightError("could not open Google sign-in in the system browser")
        deadline = monotonic() + timeout
        while outcome is None and (remaining := deadline - monotonic()) > 0:
            server.timeout = min(remaining, 1)
            server.handle_request()
    if outcome is None:
        raise PreflightError("timed out waiting for local Google sign-in")
    if outcome is False:
        raise PreflightError("Google sign-in did not grant read-only access")
    return outcome, redirect_uri


def exchange_code(client_id, client_secret, code, redirect_uri, verifier):
    body = urlencode({
        "client_id": client_id, "client_secret": client_secret, "code": code,
        "redirect_uri": redirect_uri, "code_verifier": verifier, "grant_type": "authorization_code",
    }).encode("ascii")
    request = Request(TOKEN_URL, data=body, method="POST", headers={
        "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json",
    })
    try:
        with build_opener(_NoRedirect()).open(request, timeout=10) as response:
            payload = response.read(MAX_TOKEN_RESPONSE + 1)
        if len(payload) > MAX_TOKEN_RESPONSE:
            raise ValueError("token response exceeds the size limit")
        token = json.loads(payload)
    except HTTPError as exc:
        exc.close()
        raise PreflightError(f"Google token exchange returned HTTP {exc.code}") from None
    except (URLError, OSError, ValueError):
        raise PreflightError("Google token exchange could not complete") from None
    return read_only_token(token)


def read_only_token(token):
    if (not isinstance(token, dict) or not isinstance(token.get("scope"), str)
            or frozenset(token["scope"].split()) != SCOPES
            or str(token.get("token_type", "")).casefold() != "bearer"
            or not isinstance(token.get("access_token"), str)):
        raise PreflightError("Google did not grant exactly the requested read-only scopes")
    return token["access_token"]


def check_fixtures(client, account, thread_id=None, calendar_id="primary", event_id=None):
    expected = address(account)
    endpoint = calendar_events_path(calendar_id)
    profile = client.gmail("profile", {"fields": "emailAddress"})
    actual = profile.get("emailAddress")
    if not isinstance(actual, str) or actual.casefold() != expected:
        raise PreflightError("signed in to a different Gmail account; fixture reads were stopped")
    if thread_id is not None:
        thread = client.gmail(f"threads/{provider_id(thread_id)}", {"format": "minimal", "fields": "id"})
        if thread.get("id") != thread_id:
            raise PreflightError("Google did not return the specified Gmail thread")
    if event_id is None:
        response = client.calendar(endpoint, {"maxResults": 1, "fields": "kind"})
        if response.get("kind") != "calendar#events":
            raise PreflightError("Google did not return a Calendar events response")
    else:
        event = client.calendar(f"{endpoint}/{provider_id(event_id)}", {"fields": "id,status"})
        if event.get("id") != event_id or event.get("status") == "cancelled":
            raise PreflightError("Google did not return the specified active Calendar event")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", type=Path, required=True, help="local Google Desktop app client JSON")
    parser.add_argument("--account", required=True, help="expected Gmail address")
    parser.add_argument("--thread-id", help="optional Gmail API thread ID")
    parser.add_argument("--calendar-id", default="primary")
    parser.add_argument("--event-id", help="optional Calendar API event ID")
    args = parser.parse_args(argv)
    try:
        address(args.account)
        if args.thread_id is not None:
            provider_id(args.thread_id)
        if args.event_id is not None:
            provider_id(args.event_id)
        calendar_events_path(args.calendar_id)
        client_id, client_secret = desktop_credentials(args.client)
        verifier = secrets.token_urlsafe(64)
        code, redirect_uri = get_authorization_code(client_id, verifier)
        access_token = exchange_code(client_id, client_secret, code, redirect_uri, verifier)
        client = GoogleReadClient(access_token, urllib_google_get)
        check_fixtures(client, args.account, args.thread_id, args.calendar_id, args.event_id)
    except (PreflightError, UnknownGoogleEvidence, OSError, ValueError) as exc:
        parser.exit(2, f"Google preflight: {exc}\n")
    mail = "Gmail thread" if args.thread_id is not None else "Gmail API"
    calendar = "Calendar event" if args.event_id is not None else "Calendar API"
    print(f"Verified: Google account identity, {mail}, and {calendar} (read-only).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
