"""Never load real .env files in these tests."""

import os
import stat
from pathlib import Path

import pytest

from app import annual_setup, project_key, rngd


@pytest.fixture(autouse=True)
def path(tmp_path, monkeypatch):
    for k in list(os.environ):
        if k.startswith("RNGD_"):
            monkeypatch.delenv(k)
    p = tmp_path / ".env"
    monkeypatch.setattr(rngd, "ENV_FILE", p)
    monkeypatch.setattr(annual_setup, "ENV_FILE", p)
    monkeypatch.setattr(annual_setup, "LIVE", tmp_path / "trial.db")
    return p


def no_prompt(*_):
    pytest.fail("unexpected prompt")


def test_persist_once(path, monkeypatch, capsys):
    key = "only-for-local-testing"
    monkeypatch.setattr(project_key, "secret", lambda _: key)
    project_key.configure()
    data = path.read_bytes()
    monkeypatch.setattr(project_key, "secret", no_prompt)
    monkeypatch.setattr(annual_setup, "secret", no_prompt)
    project_key.configure()
    assert path.read_bytes() == data
    assert rngd.RngdSettings.load().api_key == annual_setup.live_client().settings.api_key == key
    assert rngd.project_key() == key and key not in str(capsys.readouterr())
    monkeypatch.setenv("RNGD_API_KEY", "session-test")
    assert rngd.project_key() == rngd.RngdSettings.load().api_key == "session-test"
    assert path.read_bytes() == data


def test_settings_file_is_created_once_for_the_owner(path):
    project_key.prepare()
    example = Path(project_key.__file__).resolve().parents[1] / ".env.example"
    assert path.read_bytes() == example.read_bytes()
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    path.write_text("RNGD_DAILY_LIMIT=7\n", encoding="utf-8")
    project_key.prepare()
    assert path.read_text(encoding="utf-8") == "RNGD_DAILY_LIMIT=7\n"


def test_rejected_key_is_not_saved(path, monkeypatch):
    monkeypatch.setattr(project_key, "secret", lambda _: "typed-for-local-testing")
    seen = []

    def check(settings):
        seen.append(settings.api_key)
        raise rngd.RngdError("http_error", 401)

    with pytest.raises(rngd.RngdError):
        project_key.configure(check=check)
    assert seen == ["typed-for-local-testing"]
    assert rngd.project_key(required=False) is None or not rngd.project_key(required=False)
    assert "typed-for-local-testing" not in path.read_text(encoding="utf-8")


def test_cancel_and_custom_limit(path, monkeypatch):
    monkeypatch.setattr(project_key, "secret", lambda _: "")
    with pytest.raises(rngd.RngdError, match="cancelled"):
        project_key.configure()
    path.write_text(
        path.read_text(encoding="utf-8").replace("RNGD_DAILY_LIMIT=10000", "RNGD_DAILY_LIMIT=1234"),
        encoding="utf-8",
    )
    monkeypatch.setattr(project_key, "secret", lambda _: "not-a-real-credential")
    project_key.configure()
    assert rngd.RngdSettings.load().daily_limit == 1234


def test_unexpected_host(path, monkeypatch):
    path.write_text(
        "RNGD_BASE_URL=https://example.invalid\nRNGD_MODEL=m\nRNGD_EMBEDDING_MODEL=e\nRNGD_EMBEDDING_DIM=3\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(project_key, "secret", no_prompt)
    with pytest.raises(rngd.RngdError, match="unexpected_endpoint"):
        project_key.configure()


def test_missing_key_cannot_prompt(path, monkeypatch):
    monkeypatch.setattr(annual_setup, "secret", no_prompt)
    monkeypatch.setattr(project_key, "secret", no_prompt)
    with pytest.raises(rngd.RngdError, match="missing_RNGD_API_KEY"):
        annual_setup.live_client()
    assert not path.exists()


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("unreachable", 3),
        ("missing_key", 3),
        ("reachable", 0),
        ("probe_http_403", 3),
        ("review", 2),
    ],
)
def test_auto_separates_previous_and_never_prompts(state, expected, path, monkeypatch, capsys):
    import json

    from app import quality_trial as trial

    key = "test-local-only"
    monkeypatch.setattr(project_key, "secret", lambda _: key)
    project_key.configure()
    if state == "missing_key":
        monkeypatch.setenv("RNGD_API_KEY", "")
    monkeypatch.setattr(project_key, "secret", no_prompt)
    monkeypatch.setattr(annual_setup, "secret", no_prompt)
    monkeypatch.setattr(trial, "previous", lambda _: {"status": "verified", "version": 10})
    monkeypatch.setattr(trial, "check_offline", lambda: 0)
    monkeypatch.setattr(
        trial,
        "connectivity",
        no_prompt if state == "missing_key" else lambda: "reachable" if state == "review" else state,
    )
    called = []

    def run(folder, live):
        called.append(live)
        return {"status": "review" if state == "review" else "measured"}

    monkeypatch.setattr(trial, "run", run)
    assert trial.automate(path.parent) == expected
    raw = (path.parent / "automation.json").read_text(encoding="utf-8")
    assert key not in raw and key not in str(capsys.readouterr())
    result = json.loads(raw)
    assert result["offline"] == "passed" and result["previous"]["version"] == 10
    assert called == ([True] if expected != 3 else [])
    assert result["live"] == {3: "not_run", 0: "measured", 2: "review"}[expected]


def test_preflight_no_secret_no_redirect(monkeypatch):
    from app import quality_trial as trial

    def probe(url, **kw):
        assert url == project_key.ENDPOINT + "/models"
        assert kw == {"timeout": 5, "follow_redirects": False, "trust_env": False}
        raise trial.httpx.ConnectError("simulated")

    monkeypatch.setattr(trial.httpx, "get", probe)
    assert trial.connectivity() == "unreachable"
