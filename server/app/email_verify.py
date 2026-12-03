"""E-mail address verification: POST /auth/email/verify/send and
/auth/email/verify (routers/auth.py), 2026-12-03.

A trial's server allowances (AI credits, cloud rendering, cloud projects;
licence/seats.trial_plan) wait for a verified address, so a made-up address
cannot mint them. An address counts as verified after this link, a password
reset by e-mail (password_reset.py), a support code (support/codes.py) or a
Google sign-in (Google says the address is verified).

The link is `{SITE_URL}/verify-email/#token=<payload>.<signature>`: the token
rides in the fragment, which browsers never send to a server or a log. It is
stateless: the payload names the account, the address and the expiry (7 days),
signed with HMAC-SHA256 under a key derived from SECRET_KEY for this purpose
only, so it can never pass as a session token. Using it twice is harmless; a
changed address or a deleted account makes it invalid.
"""

import base64
import hashlib
import hmac
import json
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from .config import get_settings
from .contract_http import ContractError
from .licence import clock
from .models import User

LIFETIME = timedelta(days=7)
_PURPOSE = b"truebex email-verify v1"


def _key() -> bytes:
    return hmac.new(get_settings().secret_key.encode(), _PURPOSE, hashlib.sha256).digest()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def make_token(user: User, now: datetime) -> str:
    payload = json.dumps(
        {"u": user.id, "e": user.email, "x": int((now + LIFETIME).timestamp())}, separators=(",", ":")
    ).encode()
    body = _b64(payload)
    return f"{body}.{_b64(hmac.new(_key(), body.encode(), hashlib.sha256).digest())}"


def link(user: User, now: datetime) -> dict:
    """The mail's values."""
    token = make_token(user, now)
    return {
        "link": f"{get_settings().site_url.rstrip('/')}/verify-email/#token={token}",
        "days": LIFETIME.days,
        "email": user.email,
    }


def _invalid() -> ContractError:
    return ContractError(
        "verify_link_invalid", 410, "This verification link has expired or no longer matches your account. Ask for a new one."
    )


def confirm(db: Session, token: str, now: datetime) -> User:
    try:
        body, sig = (token or "").split(".", 1)
        good = hmac.new(_key(), body.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(_unb64(sig), good):
            raise ValueError
        data = json.loads(_unb64(body))
        user_id, email, expires = int(data["u"]), str(data["e"]), int(data["x"])
    except (ValueError, KeyError, TypeError):
        raise _invalid() from None
    user = db.get(User, user_id)
    if user is None or user.email != email or now.timestamp() >= expires:
        raise _invalid()
    mark_verified(db, user, now)
    return user


def mark_verified(db: Session, user: User, now: datetime | None = None) -> None:
    if user.email_verified_at is None:
        user.email_verified_at = now or clock.now()
        db.add(user)
        db.commit()
