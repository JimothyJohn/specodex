"""Staging access-gate cookie for the HTTP smoke suites.

The gated staging site (app/infrastructure/lib/edge/staging-gate.ts) 401s
any request without ``Cookie: specodex_gate=<token>``. CI's smoke-staging
exports STAGING_GATE_TOKEN; smoke-prod does not. ``install_gate_opener``
makes every ``urllib.request.urlopen`` in the suites carry the cookie when
the variable is set, and changes nothing when it is not.
"""

from __future__ import annotations

import os
import urllib.request
from collections.abc import Mapping

GATE_COOKIE = "specodex_gate"


def gate_headers(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """Headers to add to every request: the gate cookie, or nothing."""
    env = os.environ if environ is None else environ
    token = env.get("STAGING_GATE_TOKEN")
    return {"Cookie": f"{GATE_COOKIE}={token}"} if token else {}


def install_gate_opener(environ: Mapping[str, str] | None = None) -> bool:
    """Install a global opener that sends the gate cookie. True if installed."""
    headers = gate_headers(environ)
    if not headers:
        return False
    opener = urllib.request.build_opener()
    opener.addheaders = [
        (k, v) for k, v in opener.addheaders if k.lower() != "cookie"
    ] + list(headers.items())
    urllib.request.install_opener(opener)
    return True
