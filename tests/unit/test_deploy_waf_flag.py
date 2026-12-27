"""WAF_ENABLED reaches CDK from the places the docs say to set it."""

import pytest

from cli import quickstart


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in ("WAF_ENABLED", "DOMAIN_NAME", "CERTIFICATE_ARN", "HOSTED_ZONE_NAME"):
        monkeypatch.delenv(key, raising=False)


def _env(stage_env=None):
    return quickstart.deploy_environment(
        "dev", stage_env or {}, "111111111111", "us-east-1"
    )


def test_absent_by_default():
    assert "WAF_ENABLED" not in _env()


def test_read_from_the_stage_env_file():
    assert _env({"WAF_ENABLED": "true"})["WAF_ENABLED"] == "true"


def test_shell_wins_over_the_stage_env_file(monkeypatch):
    monkeypatch.setenv("WAF_ENABLED", "false")
    assert _env({"WAF_ENABLED": "true"})["WAF_ENABLED"] == "false"


def test_empty_ci_variable_falls_back_to_the_file(monkeypatch):
    monkeypatch.setenv("WAF_ENABLED", "")
    assert _env({"WAF_ENABLED": "true"})["WAF_ENABLED"] == "true"
