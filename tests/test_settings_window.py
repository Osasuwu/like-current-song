"""Settings window clipboard support: pasting works whatever the keyboard
layout. Everything else in the window is covered through the model."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from like_spotify.hosts.settings import window

tk = pytest.importorskip("tkinter")
from tkinter import ttk  # noqa: E402

VK_V, VK_C, VK_X, VK_A = 86, 67, 88, 65


@pytest.mark.parametrize(
    "keysym, keycode, expected",
    [
        ("Cyrillic_em", VK_V, "<<Paste>>"),
        ("Cyrillic_es", VK_C, "<<Copy>>"),
        ("Cyrillic_che", VK_X, "<<Cut>>"),
        ("Cyrillic_ef", VK_A, "<<SelectAll>>"),
    ],
)
def test_non_latin_layout_maps_by_physical_key(keysym, keycode, expected) -> None:
    assert window._clipboard_event(keysym, keycode) == expected


@pytest.mark.parametrize("keysym", ["v", "V", "c", "x", "a"])
def test_latin_letters_are_left_to_tk(keysym) -> None:
    # Tk's own binding already fires for these; mapping them too would paste twice.
    assert window._clipboard_event(keysym, VK_V) is None


def test_other_keys_are_ignored() -> None:
    assert window._clipboard_event("Cyrillic_ka", 82) is None
    assert window._clipboard_event("Return", 13) is None


@pytest.fixture
def root():
    try:
        r = tk.Tk()
    except tk.TclError as exc:  # no display
        pytest.skip(f"Tk unavailable: {exc}")
    r.withdraw()
    yield r
    r.destroy()


def test_ctrl_v_pastes_on_a_cyrillic_layout(root) -> None:
    # Tk can't synthesise a Cyrillic keysym while a Latin layout is active,
    # so the handler gets the event the binding would pass it.
    entry = ttk.Entry(root)
    entry.pack()
    root.clipboard_clear()
    root.clipboard_append("my-client-id")
    event = SimpleNamespace(keysym="Cyrillic_em", keycode=VK_V, widget=entry)

    assert window._on_ctrl_key(event) == "break"
    entry.update()

    assert entry.get() == "my-client-id"


@pytest.mark.parametrize("cls", ["TEntry", "TCombobox"])
def test_handler_is_bound_on_text_fields(root, cls) -> None:
    window._install_clipboard_support(root)

    assert "_on_ctrl_key" in root.bind_class(cls, "<Control-KeyPress>")
    assert root.bind_class(cls, "<Button-3>")



def test_undo_hotkey_round_trips_through_the_window(root, tmp_path, monkeypatch) -> None:
    """#270: the window shows the saved undo hotkey and saves an edit."""
    import json

    from like_spotify.hosts import _common
    from like_spotify.hosts.settings import model, services

    monkeypatch.setattr(_common, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr(_common, "GOOGLE_TOKEN_FILE", tmp_path / "google_token.json")
    monkeypatch.setattr(_common, "YOUTUBE_TOKEN_FILE", tmp_path / "youtube_token.json")
    monkeypatch.setattr(services, "autostart_enabled", lambda: None)
    _common.CONFIG_FILE.write_text(
        json.dumps({"spotify": {"client_id": "x"}, "trigger": {"undo_hotkey": "ctrl+alt+u"}}),
        encoding="utf-8",
    )

    w = window.SettingsWindow(root, model.ConfigDocument(), from_tray=True)
    assert w.v_undo_hotkey.get() == "ctrl+alt+u"

    w.v_undo_hotkey.set(" ctrl+alt+y ")
    s, problems = w.collect()
    assert problems == [] and s is not None
    assert model.validate(s).ok
    w.doc.save(s)

    assert _common.resolve_undo_hotkey(_common.load_config()) == "ctrl+alt+y"


def test_keyboard_check_covers_the_undo_hotkey(monkeypatch) -> None:
    import sys
    import types

    from like_spotify.hosts.settings import model

    # A combo the Windows parser accepts, so on Windows too the check gets
    # as far as the `keyboard` library (#309).
    def parse_hotkey(combo):
        if combo == "ctrl+alt+y":
            raise ValueError("unknown key")

    monkeypatch.setitem(sys.modules, "keyboard", types.SimpleNamespace(parse_hotkey=parse_hotkey))
    s = model.Settings(undo_hotkey="ctrl+alt+y")

    (problem,) = window._keyboard_problems(s)
    assert problem.startswith("Undo hotkey 'ctrl+alt+y'")


def test_save_re_authorizes_spotify_for_a_feature_switched_on(root, tmp_path, monkeypatch) -> None:
    """#322: Save with follow-artist switched on and a like-only Spotify
    sign-in opens the consent page for it, then saves it on once granted.
    #324: with the terms box ticked, which records the acceptance."""
    import json
    import time
    import types

    from like_spotify.extensions.spotify import SpotifyMusicProvider
    from like_spotify.hosts import _common
    from like_spotify.hosts.settings import model, services

    monkeypatch.setattr(_common, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr(_common, "SPOTIFY_TOKEN_FILE", tmp_path / "spotify_token.json")
    monkeypatch.setattr(_common, "GOOGLE_TOKEN_FILE", tmp_path / "google_token.json")
    monkeypatch.setattr(_common, "YOUTUBE_TOKEN_FILE", tmp_path / "youtube_token.json")
    monkeypatch.setattr(services, "autostart_enabled", lambda: None)
    monkeypatch.setitem(sys.modules, "keyboard", types.SimpleNamespace(parse_hotkey=lambda c: None))
    dialogs: list = []
    monkeypatch.setattr(window.messagebox, "showinfo", lambda *a, **k: dialogs.append(a))
    monkeypatch.setattr(window.messagebox, "showerror", lambda *a, **k: dialogs.append(a))
    closed: list = []
    monkeypatch.setattr(root, "destroy", lambda: closed.append(True))

    like_only = "user-library-modify user-library-read user-read-playback-state"
    tokens = {"access_token": "at", "refresh_token": "rt", "expires_at": time.time() + 3600}
    _common.SPOTIFY_TOKEN_FILE.write_text(
        json.dumps({**tokens, "scope": like_only}), encoding="utf-8"
    )
    _common.CONFIG_FILE.write_text(
        json.dumps(
            {
                "spotify": {"client_id": "x"},
                "storage": {"backend": "sheets"},
                "sheets": {"spreadsheet_id": "sheet-1"},
                "actions": {"follow_artist": {"enabled": False}},
            }
        ),
        encoding="utf-8",
    )
    asked: list = []

    def authorize(self, features=()) -> None:  # Spotify grants what it is asked
        asked.append(frozenset(features))
        self._tokens = {**tokens, "scope": f"{like_only} user-follow-modify user-follow-read"}
        _common.SPOTIFY_TOKEN_FILE.write_text(json.dumps(self._tokens), encoding="utf-8")

    monkeypatch.setattr(SpotifyMusicProvider, "authorize", authorize)

    w = window.SettingsWindow(root, model.ConfigDocument(), from_tray=True)
    w.v_follow_on.set(True)
    # The grant is a Spotify sign-in, so the terms box holds it (#324); this
    # sign-in is from before the terms, so the box starts unticked.
    assert w.v_terms.get() is False
    w.v_terms.set(True)
    w._on_save()
    for _ in range(200):  # the grant runs on a worker thread, polled by `after`
        if closed:
            break
        root.update()
        time.sleep(0.02)

    assert asked == [frozenset({"follow_artist"})]
    assert closed == [True] and dialogs == []
    saved = _common.load_config()
    assert saved["actions"]["follow_artist"]["enabled"] is True
    assert saved["terms"]["accepted_version"] == _common.TERMS_VERSION


@pytest.mark.skipif(sys.platform != "win32", reason="the tray registers via RegisterHotKey on Windows")
def test_keyboard_check_refuses_a_combo_the_tray_cannot_register(monkeypatch) -> None:
    """`keyboard` accepts two plain keys, RegisterHotKey doesn't (#309): the
    window must refuse it at save, not leave the tray to fail on reload."""
    import types

    from like_spotify.hosts.settings import model

    monkeypatch.setitem(sys.modules, "keyboard", types.SimpleNamespace(parse_hotkey=lambda c: None))
    s = model.Settings(hotkey="ctrl+a+b")

    (problem,) = window._keyboard_problems(s)
    assert problem.startswith("Like hotkey 'ctrl+a+b'")


def test_disconnect_spotify_button_deletes_after_a_yes_and_shows_what_is_pending(
    root, tmp_path, monkeypatch
) -> None:
    """#323: the window says while a sheet deletion waits, and its Disconnect
    button runs the disconnect only once the user said yes."""
    import json
    import time

    from like_spotify.hosts import _common
    from like_spotify.hosts.settings import model, services

    monkeypatch.setattr(_common, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr(_common, "SPOTIFY_TOKEN_FILE", tmp_path / "spotify_token.json")
    monkeypatch.setattr(_common, "GOOGLE_TOKEN_FILE", tmp_path / "google_token.json")
    monkeypatch.setattr(_common, "YOUTUBE_TOKEN_FILE", tmp_path / "youtube_token.json")
    monkeypatch.setattr(services, "autostart_enabled", lambda: None)
    _common.CONFIG_FILE.write_text(json.dumps({"spotify": {"client_id": "x"}}), encoding="utf-8")
    pending = tmp_path / "spotify_deletion_pending.json"
    pending.write_text(
        json.dumps([{"user_id": "user-a", "spreadsheet_id": "s", "disconnected_at": 1.0}]),
        encoding="utf-8",
    )
    runs: list[int] = []

    def disconnect() -> str:
        runs.append(1)
        pending.unlink()  # the sheet answered this time
        return "done-message"

    monkeypatch.setattr(services, "disconnect_spotify", disconnect)
    w = window.SettingsWindow(root, model.ConfigDocument(), from_tray=True)
    assert w.v_spotify_deletion.get() != ""

    monkeypatch.setattr(window.messagebox, "askyesno", lambda *a, **k: False)
    w._on_disconnect_spotify()
    assert runs == []

    monkeypatch.setattr(window.messagebox, "askyesno", lambda *a, **k: True)
    w._on_disconnect_spotify()
    deadline = time.monotonic() + 5
    while w.v_status.get() != "done-message" and time.monotonic() < deadline:
        root.update()
        time.sleep(0.05)

    assert runs == [1]
    assert w.v_status.get() == "done-message"
    assert w.v_spotify_deletion.get() == ""


def test_spotify_connect_waits_for_the_terms_box(root, tmp_path, monkeypatch) -> None:
    """#324: an acceptance of an older terms version shows the box unticked,
    and Connect starts no Spotify sign-in until it is ticked."""
    import json

    from like_spotify.hosts import _common
    from like_spotify.hosts.settings import model, services

    monkeypatch.setattr(_common, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr(_common, "SPOTIFY_TOKEN_FILE", tmp_path / "spotify_token.json")
    monkeypatch.setattr(_common, "GOOGLE_TOKEN_FILE", tmp_path / "google_token.json")
    monkeypatch.setattr(_common, "YOUTUBE_TOKEN_FILE", tmp_path / "youtube_token.json")
    monkeypatch.setattr(services, "autostart_enabled", lambda: None)
    _common.CONFIG_FILE.write_text(
        json.dumps(
            {"spotify": {"client_id": "x"}, "terms": {"accepted_version": "2020-01-01"}}
        ),
        encoding="utf-8",
    )
    signed_in: list = []
    monkeypatch.setattr(
        services, "connect_spotify", lambda cid, **kw: signed_in.append((cid, kw))
    )

    w = window.SettingsWindow(root, model.ConfigDocument(), from_tray=True)
    started: list = []
    monkeypatch.setattr(w, "_run_connect", lambda kind, fn, **_kw: started.append(fn))
    assert w.v_terms.get() is False

    w._on_connect_account()

    assert started == []
    assert "Terms of Service" in w.v_status.get()

    w.v_terms.set(True)
    w._on_connect_account()

    (connect,) = started
    connect()
    # Nothing extra is switched on, so it asks for the like scopes only (#322).
    assert signed_in == [("x", {"features": frozenset(), "accept_terms": True})]
