"""The online start gate: 5.15 install ids, 5.16 launch tickets, the start log (launcher repo docs/START-GATE.md)."""

import base64
import hashlib
import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.config import get_settings
from app.database import SessionLocal
from app.licence import launch as gate
from app.licence import signing
from app.licence.models import Install, Launch

from .conftest import TEST_KEY, signup
from .licence_helpers import CONTRACT, activated, bearer, error_of, published_key, verify_with


def _nonce(seed: str = "n") -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(seed.encode()).digest()).rstrip(b"=").decode()


def _launch(client, token, nonce=None, app_version="1.0.0", launcher_version="1.0.0", headers=None):
    body = {"nonce": nonce or _nonce(), "app_version": app_version, "launcher_version": launcher_version}
    return client.post("/licence/launch", json=body, headers={**bearer(token), **(headers or {})})


def _mint(client):
    res = client.post("/licence/install", json={"launcher_version": "1.0.0"}, headers=CONTRACT)
    assert res.status_code == 201, res.text
    return res.json()


def _rows():
    with SessionLocal() as db:
        return list(db.scalars(select(Launch).order_by(Launch.id)))


def test_install_mint_and_signed_out_launch(client):
    minted = _mint(client)
    assert minted["install_id"].startswith("ins_")
    token = minted["install_token"]
    assert token.startswith("tbx_ins_" + minted["install_id"] + "_")
    with SessionLocal() as db:
        row = db.get(Install, minted["install_id"])
        assert row.secret_hash == hashlib.sha256(token.encode()).hexdigest()  # only the hash is kept
        assert token not in (row.secret_hash, row.install_id)

    nonce = _nonce("app-process-1")
    res = _launch(client, token, nonce=nonce, app_version="1.0.1")
    assert res.status_code == 200, res.text
    assert res.headers["X-Truebex-Contract"] == "licence-api/1.0"
    env = res.json()["ticket"]
    doc, sig = env["document"], env["signature"]
    assert sig["alg"] == "Ed25519" and sig["kid"] == TEST_KEY["kid"]
    verify_with(published_key(client, TEST_KEY["kid"]), doc, sig["value"])  # the app's pinned lic-* key
    assert doc["schema"] == "truebex-launch/1"
    assert doc["subject"] == {"kind": "install", "id": minted["install_id"]}
    assert doc["nonce"] == nonce and doc["app_version"] == "1.0.1"
    assert doc["ticket_id"].startswith("lt_") and doc["offline_until"] is None
    issued = datetime.fromisoformat(doc["issued_at"].replace("Z", "+00:00"))
    expires = datetime.fromisoformat(doc["expires_at"].replace("Z", "+00:00"))
    assert expires - issued == timedelta(seconds=120)

    rows = _rows()
    assert len(rows) == 1
    r = rows[0]
    assert (r.kind, r.result, r.install_id, r.user_id, r.device_hash) == ("install", "issued", minted["install_id"], None, None)
    assert (r.app_version, r.launcher_version, r.ticket_id) == ("1.0.1", "1.0.0", doc["ticket_id"])
    # The start log holds no address: the table has no column for one.
    assert not {"ip", "ip_address", "client_ip", "host"} & set(Launch.__table__.columns.keys())

    # Every start gets its own ticket, bound to that start's nonce.
    second = _launch(client, token, nonce=_nonce("app-process-2")).json()["ticket"]["document"]
    assert second["ticket_id"] != doc["ticket_id"] and second["nonce"] == _nonce("app-process-2")


def test_device_launch_and_revoked_device(client):
    h = signup(client, email="gate@example.com")
    dev = activated(client, h)
    token, device_id = dev["device_token"], dev["device_id"]
    res = _launch(client, token)
    assert res.status_code == 200, res.text
    doc = res.json()["ticket"]["document"]
    assert doc["subject"] == {"kind": "device", "id": device_id}
    row = _rows()[-1]
    assert row.kind == "device" and row.result == "issued" and row.user_id is not None
    assert row.device_hash == hashlib.sha256(device_id.encode()).hexdigest() and row.install_id is None

    # Signed out (5.10): the launcher gets device_revoked, deletes the token (LC1's rule) and uses its install token.
    assert client.post("/licence/deactivate", headers=bearer(token)).status_code == 200
    error_of(_launch(client, token), 401, "device_revoked")
    row = _rows()[-1]
    assert row.result == "device_revoked" and row.device_hash == hashlib.sha256(device_id.encode()).hexdigest()


def test_refusals_and_validation(client):
    error_of(client.post("/licence/launch", json={"nonce": _nonce(), "app_version": "1.0.0"}, headers=CONTRACT), 401, "unauthenticated")
    error_of(_launch(client, "tbx_ins_ins_unknown_secret"), 401, "unauthenticated")
    error_of(_launch(client, "tbx_live_some_api_key"), 401, "unauthenticated")
    minted = _mint(client)
    token = minted["install_token"]
    for bad in ({"nonce": "short"}, {"nonce": _nonce() + "A"}, {"app_version": "1.0"}, {"launcher_version": "x"}):
        body = {"nonce": _nonce(), "app_version": "1.0.0", "launcher_version": "1.0.0", **bad}
        error_of(client.post("/licence/launch", json=body, headers=bearer(token)), 422, "validation_failed")

    # An install blocked by an admin: 403 start_refused with the reason the launcher shows.
    with SessionLocal() as db:
        row = db.get(Install, minted["install_id"])
        row.blocked_at = datetime.now(timezone.utc)
        row.blocked_reason = "This computer is blocked. Contact support@truebex.com."
        db.commit()
    err = error_of(_launch(client, token), 403, "start_refused")
    assert "support@truebex.com" in err["detail"]
    assert _rows()[-1].result == "start_refused"


def test_offline_pass_hours_and_no_signing_key(client, monkeypatch):
    token = _mint(client)["install_token"]
    monkeypatch.setattr(get_settings(), "launch_offline_hours", 72)
    doc = _launch(client, token).json()["ticket"]["document"]
    issued = datetime.fromisoformat(doc["issued_at"].replace("Z", "+00:00"))
    assert datetime.fromisoformat(doc["offline_until"].replace("Z", "+00:00")) - issued == timedelta(hours=72)
    monkeypatch.setattr(get_settings(), "launch_offline_hours", 0)

    def no_key():
        raise LookupError("no key")

    monkeypatch.setattr(signing, "licence_private_key", no_key)
    error_of(_launch(client, token), 503, "unavailable")


def test_country_only_from_the_tunnel(client):
    token = _mint(client)["install_token"]
    assert _launch(client, token, headers={"CF-IPCountry": "IQ"}).status_code == 200
    assert _rows()[-1].country == ""  # the test client is not loopback: a client cannot set its own country


def test_install_mint_is_rate_limited(client):
    codes = [client.post("/licence/install", json={}, headers={**CONTRACT, "CF-Connecting-IP": "203.0.113.9"}).status_code for _ in range(12)]
    assert codes.count(201) <= 10 and codes[-1] == 429


def test_a_locked_database_does_not_fail_a_start(client, monkeypatch):
    """SQLite's "database is locked" (a slow writer on a loaded machine, or a lock-upgrade deadlock with a background
    job) is retried after a rollback: the start gets its ticket. Other database errors still fail."""
    from sqlalchemy.exc import OperationalError

    token = _mint(client)["install_token"]
    real = gate.launch_for_install
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] < 3:
            raise OperationalError("UPDATE installs ...", {}, Exception("database is locked"))
        return real(*args, **kwargs)

    monkeypatch.setattr(gate, "launch_for_install", flaky)
    res = _launch(client, token)
    assert res.status_code == 200, res.text
    assert calls["n"] == 3 and res.json()["ticket"]["document"]["subject"]["kind"] == "install"
    assert [r.result for r in _rows()] == ["issued"]  # one start, logged once

    def broken(*args, **kwargs):
        raise OperationalError("SELECT ...", {}, Exception("no such table: installs"))

    monkeypatch.setattr(gate, "launch_for_install", broken)
    try:
        res = _launch(client, token)
        failed = res.status_code >= 500
    except OperationalError:
        failed = True  # the test client re-raises server errors
    assert failed
