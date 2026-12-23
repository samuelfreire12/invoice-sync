"""Webhook signatures: proof that a request comes from someone who knows the secret."""

import hashlib
import hmac

MAX_AGE_SECONDS = 300  # older requests are refused, so a captured one cannot be replayed later


def sign(secret: str, timestamp: str, body: str) -> str:
    return hmac.new(secret.encode(), f"{timestamp}.{body}".encode(), hashlib.sha256).hexdigest()


def is_authentic(secret: str, timestamp: str, body: str, signature: str, now: int) -> bool:
    if not (timestamp.isascii() and timestamp.isdigit() and signature.isascii()):
        return False
    if abs(now - int(timestamp)) > MAX_AGE_SECONDS:
        return False
    # compare_digest takes the same time for any wrong signature, so it leaks no hints.
    return hmac.compare_digest(sign(secret, timestamp, body), signature)
