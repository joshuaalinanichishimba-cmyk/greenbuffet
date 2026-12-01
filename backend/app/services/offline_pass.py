"""Signing and checking offline passes.

Simple version: the server signs a short note saying "this person may sell
cash on this device until this time". The device can read the note and check
the signature with the server's public key, but cannot change the note or
make a new one, because only the server holds the private key. The device
proves it is the registered device by signing with its own key, which was
made inside the browser and cannot be copied out of it.

Technical version:
- Server key: ECDSA P-256, derived from JWT_SECRET with HKDF (info
  "gb-offline-pass-v1"), so there is no second secret to keep and the key is
  the same after every restart. Changing JWT_SECRET changes it, which ends
  every pass: that is the intended effect of rotating the secret.
- A pass is base64url(JSON payload) + "." + base64url(signature), where the
  signature is the 64-byte r||s form that the browser's WebCrypto expects.
  JSON is written with sorted keys and no spaces, so both sides sign and
  check the same bytes.
- Challenges for proving a device key are stateless: an HMAC of the device,
  the person and a timestamp, valid for two minutes.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature, encode_dss_signature
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.config import settings

CHALLENGE_SECONDS = 120
_N = int("FFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551", 16)


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _server_key() -> ec.EllipticCurvePrivateKey:
    seed = HKDF(algorithm=hashes.SHA256(), length=48, salt=b"green-buffet", info=b"gb-offline-pass-v1") \
        .derive(settings.JWT_SECRET.encode())
    scalar = int.from_bytes(seed, "big") % (_N - 1) + 1
    return ec.derive_private_key(scalar, ec.SECP256R1())


def public_jwk() -> dict:
    numbers = _server_key().public_key().public_numbers()
    return {"kty": "EC", "crv": "P-256", "x": b64(numbers.x.to_bytes(32, "big")),
            "y": b64(numbers.y.to_bytes(32, "big")), "alg": "ES256", "use": "sig"}


def canonical(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sign_pass(payload: dict) -> str:
    body = canonical(payload)
    der = _server_key().sign(body, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    return f"{b64(body)}.{b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


def read_pass(token: str) -> dict | None:
    """The payload of a pass this server signed, or None if it was not."""
    try:
        body_part, sig_part = token.split(".")
        body, sig = unb64(body_part), unb64(sig_part)
        if len(sig) != 64:
            return None
        der = encode_dss_signature(int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big"))
        _server_key().public_key().verify(der, body, ec.ECDSA(hashes.SHA256()))
        return json.loads(body)
    except (ValueError, InvalidSignature, json.JSONDecodeError):
        return None


# ---- the device's own key ----------------------------------------------------

def device_key(jwk_text: str) -> ec.EllipticCurvePublicKey:
    jwk = json.loads(jwk_text)
    if jwk.get("kty") != "EC" or jwk.get("crv") != "P-256":
        raise ValueError("The device key must be an EC P-256 key.")
    x, y = int.from_bytes(unb64(jwk["x"]), "big"), int.from_bytes(unb64(jwk["y"]), "big")
    return ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key()


def clean_jwk(jwk: dict) -> str:
    """Only the public parts, in a fixed order; refuses anything else."""
    if jwk.get("kty") != "EC" or jwk.get("crv") != "P-256" or "d" in jwk:
        raise ValueError("Send only the public half of an EC P-256 key.")
    out = {"crv": "P-256", "kty": "EC", "x": str(jwk["x"]), "y": str(jwk["y"])}
    device_key(json.dumps(out))  # proves it is a real point on the curve
    return json.dumps(out, sort_keys=True, separators=(",", ":"))


def key_print(jwk_text: str) -> str:
    """A short fingerprint people can compare: the device page shows the same."""
    return hashlib.sha256(jwk_text.encode()).hexdigest()[:16]


def device_signed(jwk_text: str, message: str, signature_b64: str) -> bool:
    try:
        sig = unb64(signature_b64)
        if len(sig) != 64:
            return False
        der = encode_dss_signature(int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big"))
        device_key(jwk_text).verify(der, message.encode(), ec.ECDSA(hashes.SHA256()))
        return True
    except (ValueError, InvalidSignature, KeyError, json.JSONDecodeError):
        return False


# ---- challenges ---------------------------------------------------------------

def _mac(text: str) -> str:
    return b64(hmac.new(settings.JWT_SECRET.encode(), text.encode(), hashlib.sha256).digest())[:32]


def make_challenge(device_id: str, user_id: str) -> str:
    stamp = str(int(time.time()))
    return f"{stamp}.{_mac(f'challenge|{device_id}|{user_id}|{stamp}')}"


def challenge_ok(challenge: str, device_id: str, user_id: str) -> bool:
    try:
        stamp, mac = challenge.split(".")
        age = time.time() - int(stamp)
    except ValueError:
        return False
    return 0 <= age <= CHALLENGE_SECONDS and hmac.compare_digest(mac, _mac(f"challenge|{device_id}|{user_id}|{stamp}"))
