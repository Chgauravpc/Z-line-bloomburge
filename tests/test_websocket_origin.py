"""AC11: server.middleware.websocket_origin_allowed as a pure function of two strings.

Kept separate from the socket-level tests in test_auth_authorization.py, which prove the
function is actually wired into the handshake -- these prove the function itself is correct
without opening a socket.
"""

from server import config
from server.middleware import websocket_origin_allowed


def test_missing_origin_is_allowed():
    # Deliberate: every browser sends Origin on a WS handshake, so a request without one is
    # not a browser and cannot be the cross-site attack this check exists to stop.
    assert websocket_origin_allowed(None, "example.com") is True


def test_exact_same_origin_match_is_allowed():
    assert websocket_origin_allowed("https://example.com", "example.com") is True


def test_case_insensitive_host_match_is_allowed():
    assert websocket_origin_allowed("https://Example.COM", "example.com") is True


def test_port_mismatch_is_refused():
    assert websocket_origin_allowed("http://localhost:8080", "localhost:8000") is False


def test_cross_site_origin_is_refused():
    assert websocket_origin_allowed("https://evil.example", "example.com") is False


def test_the_literal_string_null_is_refused():
    # What a sandboxed iframe or a file:// page sends -- not our origin, must not pass.
    assert websocket_origin_allowed("null", "example.com") is False


def test_a_malformed_origin_is_refused():
    assert websocket_origin_allowed("not a url", "example.com") is False


def test_an_explicit_allowlist_entry_is_honored_even_across_a_different_host(monkeypatch):
    monkeypatch.setattr(config, "WS_ALLOWED_ORIGINS", "https://terminal.example")
    assert websocket_origin_allowed("https://terminal.example", "some-other-host") is True


def test_an_origin_not_on_the_allowlist_and_not_same_origin_is_refused(monkeypatch):
    monkeypatch.setattr(config, "WS_ALLOWED_ORIGINS", "https://terminal.example")
    assert websocket_origin_allowed("https://evil.example", "some-other-host") is False
