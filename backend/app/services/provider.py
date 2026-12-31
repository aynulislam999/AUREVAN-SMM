"""Client for the external SMM API (documented "API v2": one POST URL, form fields key + action).

Nothing from the remote side is ever returned to a client verbatim. Failures are
reduced to three kinds:
  rejected  - the remote answered with an error: the action did NOT happen
  not_sent  - the connection was never made: the action did NOT happen
  unknown   - anything else: it MAY have happened, never blindly resend
"""
import logging

import httpx2

from ..database import db

log = logging.getLogger("aurevan.integration")
transport = None  # tests set an httpx2.MockTransport here


class ProviderError(Exception):
    def __init__(self, kind, code):
        super().__init__(code)
        self.kind, self.code = kind, code


def credentials(cfg):
    """Environment variables only: nothing about the integration is stored or editable in the app."""
    return cfg.provider_url, cfg.provider_key


def _record(action, ok, code=None):
    try:
        with db.transaction() as tx:
            tx.all("INSERT INTO integration_events(action,ok,code) VALUES (%s,%s,%s)", action, ok, code)
    except Exception:
        log.exception("could not record integration event")


def call(cfg, action, **params):
    url, key = credentials(cfg)
    if not url or not key:
        raise ProviderError("not_sent", "not_configured")
    try:
        with httpx2.Client(timeout=30, transport=transport, follow_redirects=False) as client:
            response = client.post(url, data={"key": key, "action": action, **params})
    except (httpx2.ConnectError, httpx2.ConnectTimeout) as exc:
        log.warning("connect failure action=%s type=%s", action, type(exc).__name__)
        _record(action, False, "unreachable")
        raise ProviderError("not_sent", "unreachable")
    except httpx2.HTTPError as exc:
        log.warning("transport failure action=%s type=%s", action, type(exc).__name__)
        _record(action, False, "timeout")
        raise ProviderError("unknown", "timeout")
    try:
        data = response.json()
    except ValueError:
        data = None
    if response.status_code != 200 or not isinstance(data, (dict, list)):
        log.warning("bad response action=%s status=%s body=%r", action, response.status_code,
                    response.text[:500].replace(key, "***"))
        _record(action, False, "bad_response")
        raise ProviderError("unknown", "bad_response")
    if isinstance(data, dict) and data.get("error"):
        log.warning("rejected action=%s error=%r", action, str(data["error"])[:300].replace(key, "***"))
        _record(action, False, "rejected")
        raise ProviderError("rejected", "rejected")
    _record(action, True)
    return data
