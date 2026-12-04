"""The online start gate (licence-api 5.15, 5.16, 6.5; the launcher repo's docs/START-GATE.md).

Every interactive start of a Shipping Truebex needs a launch ticket: a `truebex-launch/1` document signed with the
lic-* key the app pins, bound to the app process through the nonce that process made. Only the Truebex Launcher asks
for it, identified by the app's device token (signed in) or an install token minted here (signed out). One short
row per start goes into `launches`.
"""

import base64
import binascii
import hashlib
import re
import secrets
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..contract_http import ContractError
from ..models import User
from . import clock, signing
from .ids import uuid7_hex
from .models import Device, Install, Launch

SCHEMA = "truebex-launch/1"
TICKET_TTL = timedelta(seconds=120)
INSTALL_TOKEN_PREFIX = "tbx_ins_"
_SEMVER = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def mint_install(db: Session, launcher_version: str = "") -> tuple[Install, str]:
    """5.15: a new install id and its token `tbx_ins_<install_id>_<secret>` (only the hash of the token is kept)."""
    install_id = "ins_" + uuid7_hex()
    token = f"{INSTALL_TOKEN_PREFIX}{install_id}_{secrets.token_urlsafe(32)}"
    row = Install(install_id=install_id, secret_hash=_hash(token), launcher_version=launcher_version[:32])
    db.add(row)
    db.commit()
    db.refresh(row)
    return row, token


def find_install(db: Session, token: str) -> Install | None:
    if not token.startswith(INSTALL_TOKEN_PREFIX):
        return None
    return db.scalar(select(Install).where(Install.secret_hash == _hash(token)))


def check_request(nonce: object, app_version: object, launcher_version: object) -> tuple[str, str, str]:
    """422 unless the nonce is 32 bytes of base64url and the versions are SemVer (the launcher's may be empty)."""
    fields = []
    raw = b""
    if isinstance(nonce, str) and re.fullmatch(r"[A-Za-z0-9_-]{43}", nonce):
        try:
            raw = base64.urlsafe_b64decode(nonce + "=")
        except (binascii.Error, ValueError):
            raw = b""
    if len(raw) != 32:
        fields.append({"field": "nonce", "in": "body", "message": "32 bytes of base64url (43 characters)"})
    if not isinstance(app_version, str) or not _SEMVER.match(app_version):
        fields.append({"field": "app_version", "in": "body", "message": "SemVer 2.0.0"})
    if launcher_version not in (None, "") and (not isinstance(launcher_version, str) or not _SEMVER.match(launcher_version)):
        fields.append({"field": "launcher_version", "in": "body", "message": "SemVer 2.0.0"})
    if fields:
        raise ContractError("validation_failed", 422, "; ".join(f"{f['field']}: {f['message']}" for f in fields), {"fields": fields})
    return nonce, app_version, launcher_version or ""


def log(
    db: Session,
    *,
    kind: str,
    result: str,
    user_id: int | None = None,
    install_id: str | None = None,
    device_id: str | None = None,
    app_version: str = "",
    launcher_version: str = "",
    country: str = "",
    ticket_id: str | None = None,
    now: datetime | None = None,
) -> None:
    db.add(
        Launch(
            at=now or clock.now(),
            kind=kind,
            user_id=user_id,
            install_id=install_id,
            device_hash=_hash(device_id) if device_id else None,
            app_version=(app_version or "")[:32],
            launcher_version=(launcher_version or "")[:32],
            country=(country or "")[:2].upper(),
            result=result,
            ticket_id=ticket_id,
        )
    )
    db.commit()


def issue(subject_kind: str, subject_id: str, nonce: str, app_version: str, now: datetime) -> tuple[dict, str]:
    """A signed `truebex-launch/1` envelope and its ticket id (503 when the server cannot sign)."""
    try:
        key = signing.licence_private_key()
    except LookupError:
        raise ContractError("unavailable", 503, "Truebex cannot start new sessions right now. Try again later.")
    settings = get_settings()
    ticket_id = "lt_" + secrets.token_urlsafe(16)
    hours = max(0, int(settings.launch_offline_hours or 0))
    doc = {
        "schema": SCHEMA,
        "ticket_id": ticket_id,
        "subject": {"kind": subject_kind, "id": subject_id},
        "nonce": nonce,
        "app_version": app_version,
        "issued_at": clock.rfc3339(now),
        "expires_at": clock.rfc3339(now + TICKET_TTL),
        "offline_until": clock.rfc3339(now + timedelta(hours=hours)) if hours else None,
    }
    return signing.sign_envelope(doc, key, settings.licence_key_id), ticket_id


def launch_for_device(db: Session, user: User, device: Device, nonce: str, app_version: str, launcher_version: str, country: str) -> dict:
    now = clock.now()
    envelope, ticket_id = issue("device", device.device_id, nonce, app_version, now)
    device.app_version = app_version
    device.last_seen_at = now
    db.add(device)
    log(db, kind="device", result="issued", user_id=user.id, device_id=device.device_id, app_version=app_version,
        launcher_version=launcher_version, country=country, ticket_id=ticket_id, now=now)
    return envelope


def launch_for_install(db: Session, install: Install, nonce: str, app_version: str, launcher_version: str, country: str) -> dict:
    now = clock.now()
    if install.blocked_at is not None:
        log(db, kind="install", result="start_refused", install_id=install.install_id, app_version=app_version,
            launcher_version=launcher_version, country=country, now=now)
        raise ContractError("start_refused", 403, install.blocked_reason or "Truebex may not start on this computer. Contact support@truebex.com.")
    envelope, ticket_id = issue("install", install.install_id, nonce, app_version, now)
    install.last_seen_at = now
    if launcher_version:
        install.launcher_version = launcher_version
    db.add(install)
    log(db, kind="install", result="issued", install_id=install.install_id, app_version=app_version,
        launcher_version=launcher_version, country=country, ticket_id=ticket_id, now=now)
    return envelope
