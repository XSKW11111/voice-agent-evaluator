"""Read-only Google provider access for the dedicated readiness-pilot accounts."""

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

_GMAIL = "gmail.googleapis.com"
_CALENDAR = "www.googleapis.com"
_ALLOWED_PATHS = {
    _GMAIL: (
        r"/gmail/v1/users/me/(?:profile|history|messages|drafts)"
        r"|/gmail/v1/users/me/(?:messages|threads|drafts)/[A-Za-z0-9_-]{1,256}"
    ),
    _CALENDAR: (
        r"/calendar/v3/(?:calendars/[A-Za-z0-9._%~-]+/events(?:/[A-Za-z0-9_-]{1,256})?"
        r"|users/me/calendarList/[A-Za-z0-9._%~-]+)"
    ),
}
_MAX_RESPONSE = 8 * 1024 * 1024


class UnknownGoogleEvidence(Exception):
    """A required provider fact could not be qualified."""


def utc_now():
    return datetime.now(timezone.utc)


def instant(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("a timezone-aware timestamp is required")
    return value.astimezone(timezone.utc)


def provider_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", value):
        raise ValueError("invalid Google provider ID")
    return value


def address(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,128}@[A-Za-z0-9.-]{1,253}", value
    ):
        raise ValueError("invalid bound email address")
    return value.casefold()


def calendar_key(value):
    return quote(address(value), safe="")


def calendar_events_path(calendar_id):
    key = "primary" if calendar_id == "primary" else calendar_key(calendar_id)
    return f"calendars/{key}/events"


def history_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", value):
        raise UnknownGoogleEvidence("invalid Gmail history ID")
    return int(value)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read_url(url):
    parsed = urlsplit(url)
    rule = _ALLOWED_PATHS.get(parsed.netloc)
    gmail_mutation_name = parsed.netloc == _GMAIL and parsed.path.rsplit("/", 1)[-1] in {
        "send", "insert", "import", "batchDelete", "batchModify",
    }
    if (parsed.scheme != "https" or not rule or parsed.fragment or gmail_mutation_name
            or not re.fullmatch(rule, parsed.path)):
        raise ValueError("URL is outside the read-only Google observer endpoints")
    return parsed


def urllib_google_get(url, access_token, timeout):
    """Explicit live transport. Never follows redirects or records credentials."""
    _read_url(url)
    request = Request(url, headers={"Authorization": "Bearer " + access_token,
                                    "Accept": "application/json"}, method="GET")
    try:
        with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
            return response.read(_MAX_RESPONSE + 1)
    except HTTPError as exc:
        exc.close()
        raise UnknownGoogleEvidence(f"Google HTTP {exc.code}") from None
    except (URLError, OSError):
        raise UnknownGoogleEvidence("Google request unavailable") from None


@dataclass
class GoogleReadClient:
    """Supply a local read-only access token and an explicit GET transport."""

    access_token: str = field(repr=False)
    transport: object = field(repr=False)
    clock: object = utc_now
    reads: list = field(default_factory=list, init=False)

    def __post_init__(self):
        if not isinstance(self.access_token, str) or not re.fullmatch(
            r"[A-Za-z0-9._~+/-]+={0,2}", self.access_token
        ):
            raise ValueError("invalid Google access token")

    def get(self, host, path, params=None, *, deadline=None):
        url = "https://" + host + path
        if params:
            url += "?" + urlencode(params)
        _read_url(url)
        started = instant(self.clock())
        timeout = 5.0 if deadline is None else min(5.0, (instant(deadline) - started).total_seconds())
        if timeout <= 0:
            raise UnknownGoogleEvidence("Google observation deadline reached")
        evidence = {"provider": host, "method": "GET", "path": path,
                    "started_at": started.isoformat()}
        try:
            body = self.transport(url, self.access_token, timeout)
            if not isinstance(body, bytes) or len(body) > _MAX_RESPONSE:
                raise UnknownGoogleEvidence("invalid Google response size")
            evidence["response_sha256"] = hashlib.sha256(body).hexdigest()
            result = json.loads(body)
            if not isinstance(result, dict) or "error" in result:
                raise UnknownGoogleEvidence("invalid Google response envelope")
            return result
        except UnknownGoogleEvidence as exc:
            evidence["error"] = str(exc).replace(self.access_token, "[redacted]")
            raise UnknownGoogleEvidence(evidence["error"]) from None
        except (OSError, ValueError, TypeError):
            evidence["error"] = "Google response unavailable or malformed"
            raise UnknownGoogleEvidence(evidence["error"]) from None
        finally:
            evidence["observed_at"] = instant(self.clock()).isoformat()
            self.reads.append(evidence)

    def gmail(self, relative, params=None, *, deadline=None):
        return self.get(_GMAIL, "/gmail/v1/users/me/" + relative, params, deadline=deadline)

    def calendar(self, relative, params=None, *, deadline=None):
        return self.get(_CALENDAR, "/calendar/v3/" + relative, params, deadline=deadline)


def objects(response, key):
    items = response.get(key, [])
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise UnknownGoogleEvidence(f"invalid Google {key} list")
    return items


def gmail_result_rows(page, key):
    if key not in page and page.get("resultSizeEstimate") != 0:
        raise UnknownGoogleEvidence(f"Gmail omitted {key} and an explicit empty result")
    return objects(page, key)


def gmail_pages(client, endpoint, params, *, deadline=None, max_pages=20):
    yield from _pages(client.gmail, endpoint, params, "Gmail", deadline, max_pages)


def calendar_pages(client, calendar_id, params, *, deadline=None, max_pages=20):
    yield from _pages(client.calendar, calendar_events_path(calendar_id), params, "Calendar", deadline, max_pages)


def _pages(read, endpoint, params, service, deadline, max_pages):
    seen = set()
    query = dict(params)
    for _ in range(max_pages):
        page = read(endpoint, query, deadline=deadline)
        yield page
        token = page.get("nextPageToken")
        if token is None:
            return
        if not isinstance(token, str) or not token or len(token) > 4096 or token in seen:
            raise UnknownGoogleEvidence(f"invalid or repeated {service} page token")
        seen.add(token)
        query["pageToken"] = token
    raise UnknownGoogleEvidence(f"{service} page limit reached")
