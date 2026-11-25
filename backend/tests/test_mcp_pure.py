"""Pure checks (no database) for the Claude integration: key hashing, PKCE, redirect URIs, discovery documents, origin handling."""

from __future__ import annotations

import base64
import hashlib

import pytest

from app.core.config import get_settings
from app.mcp_api import keys, oauth


def challenge_for(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")


def test_api_key_shape_and_hashing():
    k = keys.generate_api_key()
    assert k.startswith("tsk_") and keys.looks_like_api_key(k)
    assert keys.hash_token(k) == hashlib.sha256(k.encode()).hexdigest() and len(keys.hash_token(k)) == 64
    assert keys.key_display_prefix(k) == k[:12] and len(keys.key_display_prefix(k)) < len(k)
    assert keys.generate_api_key() != k
    assert not keys.looks_like_api_key("tsk_short") and not keys.looks_like_api_key("tsat_" + "x" * 40)


def test_pkce_s256():
    verifier = "a" * 43
    assert oauth.verify_pkce(verifier, challenge_for(verifier))
    assert not oauth.verify_pkce(verifier, challenge_for("b" * 43))
    assert not oauth.verify_pkce(verifier, verifier)  # "plain" is not accepted
    assert not oauth.verify_pkce("short", challenge_for("short"))  # verifier too short
    assert not oauth.verify_pkce("a" * 129, challenge_for("a" * 129))  # too long
    bad = "a" * 42 + "!"
    assert not oauth.verify_pkce(bad, challenge_for(bad))  # illegal character


@pytest.mark.parametrize("uri,ok", [
    ("https://claude.ai/api/mcp/auth_callback", True),
    ("http://localhost:53682/callback", True),
    ("http://127.0.0.1:8080/cb", True),
    ("http://[::1]:9/cb", True),
    ("http://example.com/cb", False),
    ("http://localhost.evil.com/cb", False),
    ("https://claude.ai/cb#frag", False),
    ("https://user:pw@claude.ai/cb", False),
    ("javascript:alert(1)", False),
    ("ftp://claude.ai/cb", False),
    ("not a url", False),
    ("", False),
])
def test_redirect_uri_validation(uri, ok):
    assert oauth.redirect_uri_allowed(uri) is ok


def test_expiry_helper():
    assert oauth.is_expired(100.0, now=100.0) and oauth.is_expired(99.0, now=100.0) and not oauth.is_expired(101.0, now=100.0)


def test_token_lifetimes_follow_the_design():
    assert (oauth.ACCESS_TTL, oauth.REFRESH_TTL, oauth.CODE_TTL) == (3600, 30 * 86400, 60)
    a, r = oauth.new_token(oauth.ACCESS_PREFIX), oauth.new_token(oauth.REFRESH_PREFIX)
    assert a.startswith("tsat_") and r.startswith("tsrt_") and a != r


def test_metadata_documents():
    origin = "https://api.example.com"
    as_meta = oauth.authorization_server_metadata(origin)
    assert as_meta["issuer"] == "https://api.example.com/oauth"
    assert as_meta["authorization_endpoint"] == "https://api.example.com/oauth/authorize"
    assert as_meta["code_challenge_methods_supported"] == ["S256"]
    assert as_meta["grant_types_supported"] == ["authorization_code", "refresh_token"]
    assert as_meta["registration_endpoint"].endswith("/oauth/register") and as_meta["revocation_endpoint"].endswith("/oauth/revoke")
    prm = oauth.protected_resource_metadata(origin)
    assert prm["resource"] == "https://api.example.com/mcp" and prm["authorization_servers"] == [as_meta["issuer"]]
    assert oauth.resource_metadata_url(origin) == "https://api.example.com/.well-known/oauth-protected-resource/mcp"


def test_resource_indicator_must_name_the_mcp_endpoint():
    assert oauth.resource_matches(None, "https://a.example") and oauth.resource_matches("https://a.example/mcp/", "https://a.example")
    assert not oauth.resource_matches("https://a.example/other", "https://a.example")
    assert not oauth.resource_matches("https://evil.example/mcp", "https://a.example")


def test_public_origin_uses_config_then_proxy_headers(monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "")
    get_settings.cache_clear()
    try:
        # behind a TLS-terminating proxy: scheme and host come from the forwarded headers
        assert oauth.public_origin({"Host": "internal:8000", "X-Forwarded-Proto": "https", "X-Forwarded-Host": "api.example.com"}) == "https://api.example.com"
        assert oauth.public_origin({"host": "localhost:8000"}, "http") == "http://localhost:8000"
        monkeypatch.setenv("PUBLIC_BASE_URL", "https://pinned.example.com/")
        get_settings.cache_clear()
        assert oauth.public_origin({"Host": "evil.example", "X-Forwarded-Proto": "http"}) == "https://pinned.example.com"
    finally:
        monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
        get_settings.cache_clear()


def test_client_ip_prefers_forwarded_for():
    assert oauth.client_ip({"X-Forwarded-For": "1.2.3.4, 10.0.0.1"}, "9.9.9.9") == "1.2.3.4"
    assert oauth.client_ip({}, "9.9.9.9") == "9.9.9.9"


def test_consent_base_url_defaults_to_first_frontend_origin(monkeypatch):
    monkeypatch.setenv("FRONTEND_ORIGINS", "https://app.example.com/,http://localhost:5173")
    monkeypatch.setenv("FRONTEND_URL", "")
    get_settings.cache_clear()
    try:
        assert get_settings().consent_base_url == "https://app.example.com"
        monkeypatch.setenv("FRONTEND_URL", "https://other.example.com/")
        get_settings.cache_clear()
        assert get_settings().consent_base_url == "https://other.example.com"
    finally:
        monkeypatch.delenv("FRONTEND_ORIGINS", raising=False)
        monkeypatch.delenv("FRONTEND_URL", raising=False)
        get_settings.cache_clear()
