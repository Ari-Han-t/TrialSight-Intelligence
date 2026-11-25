"""Personal API keys for the MCP endpoint. Only SHA-256 digests are stored."""

from __future__ import annotations

import hashlib
import secrets

API_KEY_PREFIX = "tsk_"
DISPLAY_PREFIX_LEN = 12


def generate_api_key() -> str:
    return API_KEY_PREFIX + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def key_display_prefix(key: str) -> str:
    return key[:DISPLAY_PREFIX_LEN]


def looks_like_api_key(value: str) -> bool:
    return value.startswith(API_KEY_PREFIX) and 20 <= len(value) <= 200
