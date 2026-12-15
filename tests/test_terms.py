"""End-user terms accepted before the first Spotify sign-in (#324).

Spotify Developer Terms V.11 require the app to have its users accept an
end-user agreement. On desktop the acceptance (with the terms version)
lives in `config.json` under `terms`; both ways to sign in to Spotify, the
`--setup` wizard and the Settings window's *Connect*, refuse to open the
browser until the current version is accepted, and a stored older version
asks again.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from like_spotify.hosts import _common, _setup
from like_spotify.hosts.settings import model, services


@pytest.fixture
def tmp_paths(tmp_path, monkeypatch) -> Iterator[Path]:
    monkeypatch.setattr(_common, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr(_common, "SPOTIFY_TOKEN_FILE", tmp_path / "spotify_token.json")
    monkeypatch.setattr(_common, "GOOGLE_TOKEN_FILE", tmp_path / "google_token.json")
    monkeypatch.setattr(_common, "YOUTUBE_TOKEN_FILE", tmp_path / "youtube_token.json")
    yield tmp_path


class _FakeProvider:
    def __init__(self, has_tokens: bool = False) -> None:
        self.has_tokens = has_tokens
        self.authorize_calls = 0

    def authorize(self, features=()) -> None:  # `features`: #322
        self.authorize_calls += 1
        self.has_tokens = True

    def missing_features(self, _features) -> tuple[str, ...]:
        # The wizard's end-of-setup grant check (#322); nothing is missing.
        return ()


@pytest.fixture
def fake_provider(monkeypatch) -> _FakeProvider:
    fp = _FakeProvider()
    monkeypatch.setattr(_common, "make_provider", lambda _cid: fp)
    return fp


def _write_config(path: Path, cfg: dict) -> None:
    path.write_text(json.dumps(cfg), encoding="utf-8")


def _read_config(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


OLD_VERSION = "2020-01-01"


# ── The stored acceptance ──────────────────────────────────────────────


def test_a_fresh_config_has_not_accepted_the_terms() -> None:
    assert _common.terms_accepted({}) is False


def test_only_the_current_version_counts_as_accepted() -> None:
    current = {"terms": {"accepted_version": _common.TERMS_VERSION}}
    old = {"terms": {"accepted_version": OLD_VERSION}}

    assert _common.terms_accepted(current) is True
    assert _common.terms_accepted(old) is False


def test_recording_stores_the_current_version_and_the_day() -> None:
    cfg = {"spotify": {"client_id": "synthetic-client"}}

    _common.record_terms_acceptance(cfg)

    assert cfg["terms"]["accepted_version"] == _common.TERMS_VERSION
    accepted_at = dt.datetime.fromisoformat(cfg["terms"]["accepted_at"])
    assert accepted_at.tzinfo is not None and accepted_at.utcoffset() == dt.timedelta(0)
    assert cfg["spotify"] == {"client_id": "synthetic-client"}  # nothing else touched


# ── Settings window: services.connect_spotify ──────────────────────────


def test_window_connect_refuses_before_the_terms_are_accepted(
    tmp_paths, fake_provider
) -> None:
    with pytest.raises(_common.TermsNotAcceptedError, match="Terms of Service"):
        services.connect_spotify("cid", accept_terms=False)

    assert fake_provider.authorize_calls == 0
    assert not _common.CONFIG_FILE.exists()


def test_window_connect_records_acceptance_before_signing_in(
    tmp_paths, monkeypatch
) -> None:
    _write_config(_common.CONFIG_FILE, {"trigger": {"hotkey": "ctrl+alt+l"}})
    on_disk_at_authorize: list[dict] = []

    class _Recording(_FakeProvider):
        def authorize(self, features=()) -> None:
            on_disk_at_authorize.append(_read_config(_common.CONFIG_FILE))
            super().authorize(features)

    fp = _Recording()
    monkeypatch.setattr(_common, "make_provider", lambda _cid: fp)

    services.connect_spotify("cid", accept_terms=True)

    assert fp.authorize_calls == 1
    # Stored before the browser opens, so a sign-in never outruns its record.
    assert on_disk_at_authorize[0]["terms"]["accepted_version"] == _common.TERMS_VERSION
    saved = _read_config(_common.CONFIG_FILE)
    assert saved["trigger"] == {"hotkey": "ctrl+alt+l"}  # the rest is kept
    assert saved["terms"]["accepted_version"] == _common.TERMS_VERSION


def test_window_connect_signs_in_without_asking_once_accepted(
    tmp_paths, fake_provider
) -> None:
    _write_config(
        _common.CONFIG_FILE,
        {"terms": {"accepted_version": _common.TERMS_VERSION, "accepted_at": "x"}},
    )

    services.connect_spotify("cid", accept_terms=False)

    assert fake_provider.authorize_calls == 1
    assert _read_config(_common.CONFIG_FILE)["terms"]["accepted_at"] == "x"


def test_window_connect_asks_again_after_the_terms_changed(
    tmp_paths, fake_provider
) -> None:
    _write_config(_common.CONFIG_FILE, {"terms": {"accepted_version": OLD_VERSION}})

    with pytest.raises(_common.TermsNotAcceptedError):
        services.connect_spotify("cid", accept_terms=False)

    assert fake_provider.authorize_calls == 0


def test_window_connect_never_overwrites_an_unreadable_config(
    tmp_paths, fake_provider
) -> None:
    _common.CONFIG_FILE.write_text("{ not json", encoding="utf-8")

    with pytest.raises(ValueError, match="not valid JSON"):
        services.connect_spotify("cid", accept_terms=True)

    assert _common.CONFIG_FILE.read_text(encoding="utf-8") == "{ not json"
    assert fake_provider.authorize_calls == 0


def test_window_save_keeps_the_acceptance_connect_wrote(
    tmp_paths, fake_provider
) -> None:
    """The window opened on a config without `terms`; Connect wrote it
    meanwhile. Save must not put the stale copy back."""
    _write_config(_common.CONFIG_FILE, {"spotify": {"client_id": "cid"}})
    doc = model.ConfigDocument()

    services.connect_spotify("cid", accept_terms=True)
    doc.save(doc.initial_settings())

    assert _common.terms_accepted(_common.load_config())


def test_window_opens_with_the_box_ticked_only_for_the_current_version(
    tmp_paths,
) -> None:
    _write_config(_common.CONFIG_FILE, {"terms": {"accepted_version": OLD_VERSION}})
    assert services.terms_accepted_on_disk() is False

    _write_config(
        _common.CONFIG_FILE, {"terms": {"accepted_version": _common.TERMS_VERSION}}
    )
    assert services.terms_accepted_on_disk() is True


# ── --setup wizard ─────────────────────────────────────────────────────


def _scripted_input(answers: list[str]):
    answers = list(answers)

    def _input(prompt: str = "") -> str:
        if not answers:
            raise AssertionError(f"wizard asked for more input than scripted: {prompt!r}")
        return answers.pop(0)

    return _input


def test_wizard_declining_the_terms_stops_before_the_browser(
    tmp_paths, fake_provider, monkeypatch
) -> None:
    monkeypatch.setattr("builtins.input", _scripted_input(["synthetic-client", "n"]))

    with pytest.raises(_setup._SetupAbort, match="Terms of Service"):
        _setup._setup_spotify({}, reauth=False)

    assert fake_provider.authorize_calls == 0
    assert not _common.terms_accepted(_common.load_config())


def test_wizard_accepting_the_terms_records_them_then_signs_in(
    tmp_paths, fake_provider, monkeypatch
) -> None:
    monkeypatch.setattr("builtins.input", _scripted_input(["synthetic-client", "y"]))
    cfg: dict = {}

    _setup._setup_spotify(cfg, reauth=False)

    assert fake_provider.authorize_calls == 1
    assert cfg["terms"]["accepted_version"] == _common.TERMS_VERSION
    # Saved before the browser round-trip, like the client id.
    assert _common.terms_accepted(_common.load_config())


def test_wizard_asks_again_after_the_terms_changed(
    tmp_paths, fake_provider, monkeypatch
) -> None:
    monkeypatch.setattr("builtins.input", _scripted_input(["synthetic-client", "y"]))
    cfg = {"terms": {"accepted_version": OLD_VERSION}}

    _setup._setup_spotify(cfg, reauth=False)

    assert cfg["terms"]["accepted_version"] == _common.TERMS_VERSION
    assert fake_provider.authorize_calls == 1


def test_wizard_does_not_ask_when_the_current_version_is_accepted(
    tmp_paths, fake_provider, monkeypatch
) -> None:
    # One answer only: a terms prompt would trip the scripted-input guard.
    monkeypatch.setattr("builtins.input", _scripted_input(["synthetic-client"]))
    cfg = {"terms": {"accepted_version": _common.TERMS_VERSION}}

    _setup._setup_spotify(cfg, reauth=False)

    assert fake_provider.authorize_calls == 1


def test_wizard_does_not_ask_when_no_sign_in_happens(tmp_paths, monkeypatch) -> None:
    """Already signed in and not --reauth: there is no sign-in to gate."""
    fp = _FakeProvider(has_tokens=True)
    monkeypatch.setattr(_common, "make_provider", lambda _cid: fp)
    monkeypatch.setattr("builtins.input", _scripted_input(["synthetic-client"]))

    _setup._setup_spotify({}, reauth=False)

    assert fp.authorize_calls == 0
