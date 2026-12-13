"""The smoke suites' gate-cookie logic, and cli.quickstart's staging bits."""

import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from cli import quickstart
from tests import _gate


def test_headers_absent_when_unset():
    assert _gate.gate_headers({}) == {}
    assert _gate.gate_headers({"STAGING_GATE_TOKEN": ""}) == {}


def test_headers_carry_cookie_when_set():
    assert _gate.gate_headers({"STAGING_GATE_TOKEN": "abc"}) == {
        "Cookie": "specodex_gate=abc"
    }


class _Echo(BaseHTTPRequestHandler):
    def do_GET(self):
        body = (self.headers.get("Cookie") or "").encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def echo_url():
    srv = HTTPServer(("127.0.0.1", 0), _Echo)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_port}/"
    srv.shutdown()
    srv.server_close()
    urllib.request.install_opener(urllib.request.build_opener())


def test_installed_opener_sends_cookie_on_the_wire(echo_url):
    assert _gate.install_gate_opener({"STAGING_GATE_TOKEN": "tok"})
    with urllib.request.urlopen(echo_url) as r:
        assert r.read() == b"specodex_gate=tok"


def test_no_opener_installed_and_no_cookie_when_unset(echo_url):
    assert not _gate.install_gate_opener({})
    with urllib.request.urlopen(echo_url) as r:
        assert r.read() == b""


def test_health_request_cookie_only_when_env_set(monkeypatch):
    monkeypatch.delenv("STAGING_GATE_TOKEN", raising=False)
    assert quickstart._health_request("http://x").get_header("Cookie") is None
    monkeypatch.setenv("STAGING_GATE_TOKEN", "tok")
    assert (
        quickstart._health_request("http://x").get_header("Cookie")
        == "specodex_gate=tok"
    )


@pytest.mark.parametrize("fn", ["health_check", "health_check_verbose"])
def test_health_checks_send_cookie(echo_url, monkeypatch, fn):
    seen = []
    real = quickstart.urlopen

    def spy(req, timeout=None):
        seen.append(req.get_header("Cookie"))
        return real(req, timeout=timeout)

    monkeypatch.setattr(quickstart, "urlopen", spy)
    monkeypatch.setenv("STAGING_GATE_TOKEN", "tok")
    base = echo_url.rstrip("/")
    if fn == "health_check":
        quickstart.health_check(base, retries=1)
    else:
        quickstart.health_check_verbose(base, 1)
    assert seen == ["specodex_gate=tok"]


def _env(stage, stage_env=None):
    return quickstart.deploy_environment(
        stage, stage_env or {}, "111111111111", "us-east-1"
    )


@pytest.fixture
def clean_domain_env(monkeypatch):
    for k in ("DOMAIN_NAME", "HOSTED_ZONE_NAME", "CERTIFICATE_ARN"):
        monkeypatch.delenv(k, raising=False)


def test_staging_defaults_domain(clean_domain_env):
    e = _env("staging")
    assert e["DOMAIN_NAME"] == "staging.specodex.advin.io"
    assert e["HOSTED_ZONE_NAME"] == "advin.io"
    assert "CERTIFICATE_ARN" not in e


def test_staging_environ_beats_default(clean_domain_env, monkeypatch):
    monkeypatch.setenv("DOMAIN_NAME", "s2.example.com")
    assert _env("staging")["DOMAIN_NAME"] == "s2.example.com"


def test_staging_env_file_beats_default(clean_domain_env):
    e = _env(
        "staging", {"DOMAIN_NAME": "f.example.com", "HOSTED_ZONE_NAME": "example.com"}
    )
    assert (e["DOMAIN_NAME"], e["HOSTED_ZONE_NAME"]) == ("f.example.com", "example.com")


def test_environ_beats_env_file_on_staging(clean_domain_env, monkeypatch):
    monkeypatch.setenv("DOMAIN_NAME", "env.example.com")
    assert (
        _env("staging", {"DOMAIN_NAME": "f.example.com"})["DOMAIN_NAME"]
        == "env.example.com"
    )


def test_dev_gets_no_default(clean_domain_env):
    e = _env("dev")
    assert "DOMAIN_NAME" not in e and "HOSTED_ZONE_NAME" not in e


def test_prod_gets_no_default_and_still_fails(clean_domain_env):
    with pytest.raises(BaseException):
        _env("prod")
    with pytest.raises(BaseException):
        _env("prod", {"CERTIFICATE_ARN": "arn:x"})
