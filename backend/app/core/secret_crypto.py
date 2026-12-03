"""
backend/app/core/secret_crypto.py
Authenticated encryption and masking helpers for user-provided API secrets.
Uses Python standard library primitives keyed from JWT_SECRET_KEY so no extra
cryptographic packages are required.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets as py_secrets

from app.core.config import get_settings

_VERSION_PREFIX = "v1:"
_NONCE_LEN = 16
_TAG_LEN = 32


def _derive_keys(secret: str) -> tuple[bytes, bytes]:
    enc_key = hashlib.sha256(f"enc:{secret}".encode("utf-8")).digest()
    mac_key = hashlib.sha256(f"mac:{secret}".encode("utf-8")).digest()
    return enc_key, mac_key


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    blocks = bytearray()
    counter = 0
    while len(blocks) < length:
        block = hmac.new(
            enc_key,
            nonce + counter.to_bytes(4, "big"),
            hashlib.sha256,
        ).digest()
        blocks.extend(block)
        counter += 1
    return bytes(blocks[:length])


def encrypt_secret(plaintext: str, *, secret_key: str | None = None) -> str:
    """Encrypt a secret string with authenticated stream encryption."""
    key_material = secret_key or get_settings().jwt_secret_key
    enc_key, mac_key = _derive_keys(key_material)
    nonce = py_secrets.token_bytes(_NONCE_LEN)
    data = plaintext.encode("utf-8")
    stream = _keystream(enc_key, nonce, len(data))
    ciphertext = bytes(a ^ b for a, b in zip(data, stream))
    tag = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).digest()
    payload = base64.urlsafe_b64encode(nonce + ciphertext + tag).decode("ascii")
    return f"{_VERSION_PREFIX}{payload}"


def decrypt_secret(token: str, *, secret_key: str | None = None) -> str:
    """Decrypt and verify a secret string created by encrypt_secret."""
    if not token or not token.startswith(_VERSION_PREFIX):
        raise ValueError("Invalid encrypted secret format.")

    key_material = secret_key or get_settings().jwt_secret_key
    enc_key, mac_key = _derive_keys(key_material)
    raw = base64.urlsafe_b64decode(token[len(_VERSION_PREFIX):].encode("ascii"))
    if len(raw) < _NONCE_LEN + _TAG_LEN:
        raise ValueError("Corrupted encrypted secret payload.")

    nonce = raw[:_NONCE_LEN]
    ciphertext = raw[_NONCE_LEN:-_TAG_LEN]
    tag = raw[-_TAG_LEN:]

    expected_tag = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected_tag):
        raise ValueError("Secret authentication tag verification failed.")

    stream = _keystream(enc_key, nonce, len(ciphertext))
    plaintext = bytes(a ^ b for a, b in zip(ciphertext, stream))
    return plaintext.decode("utf-8")


def mask_api_key(api_key: str | None) -> str:
    """Return a safe masked preview of an API key (e.g. AIza••••1234)."""
    if not api_key:
        return ""
    cleaned = api_key.strip()
    if len(cleaned) <= 8:
        return "••••"
    return f"{cleaned[:4]}••••{cleaned[-4:]}"


def fingerprint_api_key(api_key: str) -> str:
    """Return a stable non-reversible fingerprint for a key."""
    return hashlib.sha256(api_key.strip().encode("utf-8")).hexdigest()[:12]
