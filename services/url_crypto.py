"""
Authenticated URL Token Encryption Service.
Hides raw database IDs and sequential document identifiers (FTR-*, NOT-*, NEWS-*, ObjectId)
in browser URLs using pure-stdlib authenticated symmetric encryption (Encrypt-then-MAC):

- Stream cipher: HMAC-SHA256 in counter mode with a random 12-byte nonce
- Integrity / Authenticity: 16-byte truncated HMAC-SHA256 tag over (purpose | user_scope | nonce | ciphertext)
- Key derivation: Domain-separated subkeys from Flask's SECRET_KEY
- Purpose binding: Tokens minted for one entity type (e.g. 'app') cannot be replayed on another (e.g. 'news')
- User binding: When authenticated, tokens are bound to the current user's ID so copied URLs cannot
  be reused by another user account.

Zero external C dependencies — works identically on local Windows, Vercel, and Render.
"""

import base64
import hashlib
import hmac
import secrets
from flask import current_app, has_request_context
from flask_login import current_user
from werkzeug.routing import BaseConverter, ValidationError

NONCE_SIZE = 12
TAG_SIZE = 16


def _get_master_key():
    """Returns the raw key bytes derived from Flask SECRET_KEY."""
    secret = current_app.config.get("SECRET_KEY", "")
    if isinstance(secret, str):
        secret = secret.encode("utf-8")
    return hashlib.sha256(b"ufts-url-crypto-v1:" + secret).digest()


def _derive_subkeys(master_key, purpose, user_scope):
    """Derives independent encryption and MAC subkeys scoped to purpose and user."""
    context = f"{purpose}:{user_scope}".encode("utf-8")
    enc_key = hmac.new(master_key, b"enc:" + context, hashlib.sha256).digest()
    mac_key = hmac.new(master_key, b"mac:" + context, hashlib.sha256).digest()
    return enc_key, mac_key


def _keystream(enc_key, nonce, length):
    """Generates a deterministic HMAC-SHA256 CTR keystream."""
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hmac.new(enc_key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def _current_user_scope(explicit_user_id=None):
    """
    Returns user scope string for binding encrypted URL tokens.
    Binds to the active authenticated user's ID when available.
    """
    if explicit_user_id is not None:
        return str(explicit_user_id)
    if has_request_context():
        try:
            if current_user.is_authenticated:
                return str(current_user.id)
        except Exception:
            pass
    return "anon"


def encrypt_url_id(raw_value, purpose="id", user_id=None):
    """
    Encrypts a raw identifier into an opaque, URL-safe, tamper-proof token.
    Returns empty string only if raw_value is None/empty.
    """
    if raw_value is None:
        return ""
    raw_str = str(raw_value).strip()
    if not raw_str:
        return ""

    master_key = _get_master_key()
    user_scope = _current_user_scope(user_id)
    enc_key, mac_key = _derive_subkeys(master_key, purpose, user_scope)

    plaintext = raw_str.encode("utf-8")
    nonce = secrets.token_bytes(NONCE_SIZE)
    stream = _keystream(enc_key, nonce, len(plaintext))
    ciphertext = bytes(p ^ s for p, s in zip(plaintext, stream))

    aad = f"{purpose}:{user_scope}".encode("utf-8")
    tag = hmac.new(mac_key, aad + b"|" + nonce + ciphertext, hashlib.sha256).digest()[:TAG_SIZE]

    blob = nonce + ciphertext + tag
    return base64.urlsafe_b64encode(blob).rstrip(b"=").decode("ascii")


def decrypt_url_id(token, purpose="id", user_id=None):
    """
    Verifies and decrypts an opaque URL token.
    Returns the original plaintext identifier string, or None if invalid, tampered,
    wrong purpose, or bound to a different user.
    """
    if not token or not isinstance(token, str):
        return None
    # Reject obviously invalid characters or raw IDs fast
    if len(token) < 38 or len(token) > 512:
        return None
    try:
        pad_len = (-len(token)) % 4
        blob = base64.urlsafe_b64decode(token + ("=" * pad_len))
    except Exception:
        return None

    if len(blob) <= NONCE_SIZE + TAG_SIZE:
        return None

    nonce = blob[:NONCE_SIZE]
    tag = blob[-TAG_SIZE:]
    ciphertext = blob[NONCE_SIZE:-TAG_SIZE]

    master_key = _get_master_key()
    user_scope = _current_user_scope(user_id)
    enc_key, mac_key = _derive_subkeys(master_key, purpose, user_scope)

    aad = f"{purpose}:{user_scope}".encode("utf-8")
    expected_tag = hmac.new(mac_key, aad + b"|" + nonce + ciphertext, hashlib.sha256).digest()[:TAG_SIZE]
    if not hmac.compare_digest(tag, expected_tag):
        return None

    stream = _keystream(enc_key, nonce, len(ciphertext))
    try:
        plaintext = bytes(c ^ s for c, s in zip(ciphertext, stream)).decode("utf-8")
    except UnicodeDecodeError:
        return None
    return plaintext if plaintext else None


def make_encrypted_converter(purpose):
    """Factory creating a Flask/Werkzeug URL converter bound to a specific resource purpose."""

    class _EncryptedIDConverter(BaseConverter):
        regex = r"[A-Za-z0-9_\-]{38,512}"

        def to_python(self, value):
            decrypted = decrypt_url_id(value, purpose=purpose)
            if decrypted is None:
                raise ValidationError()
            return decrypted

        def to_url(self, value):
            if value is None:
                return ""
            return encrypt_url_id(value, purpose=purpose)

    _EncryptedIDConverter.__name__ = f"Encrypted_{purpose}_Converter"
    return _EncryptedIDConverter


ENCRYPTED_CONVERTERS = {
    "enc_app": make_encrypted_converter("app"),
    "enc_notif": make_encrypted_converter("notif"),
    "enc_off_notif": make_encrypted_converter("off_notif"),
    "enc_news": make_encrypted_converter("news"),
    "enc_user": make_encrypted_converter("user"),
    "enc_dept": make_encrypted_converter("dept"),
    "enc_fac": make_encrypted_converter("fac"),
    "enc_stu": make_encrypted_converter("stu"),
    "enc_desig": make_encrypted_converter("desig"),
}

# Endpoints that intentionally remain unencrypted (public auth, static assets, gateway itself)
PUBLIC_UNENCRYPTED_ENDPOINTS = {
    "static",
    "index",
    "auth.login",
    "auth.logout",
    "auth.initial_setup",
    "auth.access_denied",
    "encrypted_gateway",
}


def should_encrypt_endpoint(endpoint, raw_path=""):
    """
    Returns True if an internal Flask endpoint should be wrapped behind `/p/<encrypted_token>`.
    Excludes public auth pages, static assets, the gateway itself, and JSON `/api/` endpoints.
    """
    if not endpoint or endpoint in PUBLIC_UNENCRYPTED_ENDPOINTS:
        return False
    if raw_path.startswith("/static/") or raw_path.startswith("/p/"):
        return False
    if "/api/" in raw_path or raw_path.startswith("/api/"):
        return False
    return True


def encrypt_path_token(raw_path, user_id=None):
    """
    Encrypts a full internal URL path + optional query string into an opaque route token
    bound to `purpose='route'` and the authenticated user's ID.
    """
    if not raw_path or not raw_path.startswith("/") or raw_path.startswith("//"):
        return ""
    return encrypt_url_id(raw_path, purpose="route", user_id=user_id)


def decrypt_path_token(token, user_id=None):
    """
    Decrypts an opaque `/p/<token>` route token back into `(internal_path, query_string)`.
    Returns `(None, None)` if invalid, tampered, bound to another user, or malformed.
    """
    if not token or not isinstance(token, str) or len(token) > 2048:
        return None, None
    try:
        pad_len = (-len(token)) % 4
        import base64
        blob = base64.urlsafe_b64decode(token + ("=" * pad_len))
    except Exception:
        return None, None
    if len(blob) <= NONCE_SIZE + TAG_SIZE:
        return None, None

    nonce = blob[:NONCE_SIZE]
    tag = blob[-TAG_SIZE:]
    ciphertext = blob[NONCE_SIZE:-TAG_SIZE]

    master_key = _get_master_key()
    user_scope = _current_user_scope(user_id)
    enc_key, mac_key = _derive_subkeys(master_key, "route", user_scope)

    aad = f"route:{user_scope}".encode("utf-8")
    expected_tag = hmac.new(mac_key, aad + b"|" + nonce + ciphertext, hashlib.sha256).digest()[:TAG_SIZE]
    if not hmac.compare_digest(tag, expected_tag):
        return None, None

    stream = _keystream(enc_key, nonce, len(ciphertext))
    try:
        raw = bytes(c ^ s for c, s in zip(ciphertext, stream)).decode("utf-8")
    except UnicodeDecodeError:
        return None, None

    if not raw.startswith("/") or raw.startswith("//") or "\r" in raw or "\n" in raw:
        return None, None

    if "?" in raw:
        path, qs = raw.split("?", 1)
    else:
        path, qs = raw, ""
    if not path.startswith("/"):
        return None, None
    return path, qs
