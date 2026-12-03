"""What a trial and a floating seat may use on the server (2026-12-03).

* A trial keeps its features and its desktop document (licence-api 5.6 is
  unchanged), but its AI credits, cloud render units, cloud projects and
  storage are 0 until the account's e-mail address is verified, then
  TRIAL_AI_CREDITS / TRIAL_CLOUD_CU a month and Pro's projects and storage.
* The address is verified by the link mailed at sign-up (or asked for again),
  a Google sign-in, a password reset or a support code. The link is signed for
  that purpose only and never works as a session.
* A floating seat's members share the pool's allowances: adding floating
  members never adds AI credits, render units or storage.
"""

import re
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

from app import email_verify, mail
from app.ai import credits
from app.config import get_settings
from app.database import SessionLocal
from app.licence import seats
from app.models import User
from app.projects import quotas as project_quotas
from app.render import quotas as render_quotas

from .conftest import signup
from .org_helpers import grant, join, make_org, set_floating
from .project_helpers import Person


@pytest.fixture()
def real_trial(monkeypatch):
    """The production defaults (conftest gives old tests Pro's numbers)."""
    s = get_settings()
    monkeypatch.setattr(s, "trial_ai_credits", 500)
    monkeypatch.setattr(s, "trial_cloud_cu", 30)


def _user(email: str) -> User:
    with SessionLocal() as db:
        return db.scalar(select(User).where(User.email == email))


def _allowances(email: str) -> tuple:
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email))
        plan = seats.usage_plan(db, user)
        return (
            plan.id,
            credits.allowance_for(plan),
            render_quotas.allowance(plan),
            project_quotas.limit(plan, "cloud_projects"),
            project_quotas.limit(plan, "cloud_bytes"),
        )


def _link_token(email: str) -> str:
    msg = next(m for m in reversed(mail.OUTBOX) if m.to == email and m.template == "email_verify")
    return re.search(r"/verify-email/#token=([A-Za-z0-9_.-]+)", msg.text).group(1)


def test_unverified_trial_gets_features_but_no_metered_allowances(client, real_trial):
    mail.OUTBOX.clear()
    p = Person(client, "new@example.com", verified=False)
    # The trial itself starts as before and holds the Pro document.
    account = client.get("/licence/account", headers={"Authorization": f"Bearer {p.token}"}).json()
    assert account["plan"] == "pro" and account["trial"]["active"]
    assert _allowances("new@example.com") == ("pro", 0, 0, 0, 0)
    me = client.get("/auth/me", headers=p.session).json()
    assert me["email_verified"] is False
    # Cloud projects: refused with the reason, in the usual envelope.
    res = client.post("/projects", json={"name": "House", "doc_version": 38}, headers=p.dev)
    assert res.status_code == 403 and res.json()["code"] == "quota_exceeded"
    assert "Verify your e-mail address" in res.json()["detail"]
    # AI: no monthly credits.
    assert client.get("/account/ai", headers=p.session).json()["balance"]["allowance_monthly"] == 0

    # The link mailed at sign-up verifies the address; the allowances follow.
    res = client.post("/auth/email/verify", json={"token": _link_token("new@example.com")})
    assert res.status_code == 200 and res.json()["email_verified"] is True
    plan, ai, cu, projects, _ = _allowances("new@example.com")
    assert (plan, ai, cu) == ("pro", 500, 30) and projects > 0
    assert client.post("/projects", json={"name": "House", "doc_version": 38}, headers=p.dev).status_code == 201
    assert client.get("/account/ai", headers=p.session).json()["balance"]["allowance_monthly"] == 500


def test_paid_plans_are_unchanged(client):
    """Only a trial and a floating seat's share change; Free and Pro read as before."""
    signup(client, "free@example.com")
    assert _allowances("free@example.com")[1:4] == (0, 0, 0)


def test_verify_link_rules(client):
    mail.OUTBOX.clear()
    h = signup(client, "link@example.com")
    token = _link_token("link@example.com")
    # Never a session.
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    # Tampered, or signed with a session's key: refused.
    body, sig = token.split(".")
    for bad in (f"{body}.{sig[:-2]}AA", f"{body[:-2]}AA.{sig}", "x" * 40):
        res = client.post("/auth/email/verify", json={"token": bad})
        assert res.status_code == 410 and res.json()["code"] == "verify_link_invalid"
    # A link for an address the account no longer has: refused.
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == "link@example.com"))
        old = email_verify.make_token(user, datetime.now(timezone.utc))
        db.execute(update(User).where(User.id == user.id).values(email="moved@example.com"))
        db.commit()
    assert client.post("/auth/email/verify", json={"token": old}).status_code == 410
    with SessionLocal() as db:
        db.execute(update(User).where(User.email == "moved@example.com").values(email="link@example.com"))
        db.commit()
    # Expired: refused.
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == "link@example.com"))
        stale = email_verify.make_token(user, datetime.now(timezone.utc) - timedelta(days=8))
    assert client.post("/auth/email/verify", json={"token": stale}).status_code == 410
    assert _user("link@example.com").email_verified_at is None
    # The good one, twice: both fine.
    assert client.post("/auth/email/verify", json={"token": token}).status_code == 200
    assert client.post("/auth/email/verify", json={"token": token}).status_code == 200
    assert client.post("/auth/email/verify/send", headers=h).json() == {"status": "verified"}


def test_send_again_is_rate_limited(client):
    mail.OUTBOX.clear()
    h = signup(client, "again@example.com")
    assert client.post("/auth/email/verify/send").status_code == 401
    answers = [client.post("/auth/email/verify/send", headers=h) for _ in range(4)]
    assert [r.status_code for r in answers[:3]] == [202, 202, 202]
    assert answers[3].status_code == 429 and answers[3].json()["code"] == "rate_limited"
    sent = [m for m in mail.OUTBOX if m.to == "again@example.com" and m.template == "email_verify"]
    assert len(sent) == 4  # sign-up + three


def test_google_sign_in_verifies_the_address(client, monkeypatch):
    from app.routers import auth

    monkeypatch.setattr(get_settings(), "google_client_id", "test-client")
    monkeypatch.setattr(
        auth, "verify_google_credential",
        lambda credential: {"sub": "g-123", "email": "g@example.com", "email_verified": True, "name": "G"},
    )
    signup(client, "g@example.com")
    assert _user("g@example.com").email_verified_at is None
    res = client.post("/auth/google", json={"credential": "x" * 40})
    assert res.status_code == 200, res.text
    assert _user("g@example.com").email_verified_at is not None


def test_floating_members_share_the_pool(client):
    h = signup(client, "owner@example.com")
    org = make_org(client, h)
    grant(org["slug"], "team", 2)
    set_floating(client, h, org["id"], 1)
    team = None
    for i in range(4):
        join(client, h, org["id"], f"f{i}@example.com", seat="floating")
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == "f0@example.com"))
        assert seats.seat_source(db, user).kind == "floating"
        from app.plans import get_plan

        team = get_plan("team")
        full = (credits.allowance_for(team), render_quotas.allowance(team), project_quotas.limit(team, "cloud_bytes"))
    plan, ai, cu, _, size = _allowances("f0@example.com")
    assert plan == "team"
    # One floating seat, four members: a quarter each, so never more than one seat's worth.
    assert (ai, cu, size) == (full[0] // 4, full[1] // 4, full[2] // 4)
    # The document is unchanged: still Team.
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == "f0@example.com"))
        assert seats.seat_source(db, user).plan == "team"


def test_one_floating_member_per_seat_keeps_the_whole_allowance(client):
    h = signup(client, "owner2@example.com")
    org = make_org(client, h, "Studio South")
    grant(org["slug"], "team", 3)
    set_floating(client, h, org["id"], 2)
    for i in range(2):
        join(client, h, org["id"], f"g{i}@example.com", seat="floating")
    from app.plans import get_plan

    team = get_plan("team")
    assert _allowances("g0@example.com")[1:3] == (credits.allowance_for(team), render_quotas.allowance(team))
