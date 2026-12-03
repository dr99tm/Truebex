"""Refunds and chargebacks at Stripe end what they paid for (2026-12-03).

A dispute, or a full refund of a subscription's latest invoice, cancels the
subscription at Stripe and drops the plan; a partial refund or a refund of an
older invoice changes nothing; a refunded or disputed AI credit pack gives
back what is left of its credits. Stripe's state is fetched again, never
taken from the event. Stripe calls are monkeypatched; webhooks are signed as
test_billing does.
"""

import time

import pytest
import stripe
from sqlalchemy import select

from app.ai import credits
from app.ai.models import AiCreditLedger, AiTopUp
from app.config import get_settings
from app.database import SessionLocal
from app.models import BillingEvent, User

from .conftest import CONSENT, STRIPE_SUBS, signup
from .project_helpers import Person
from .test_billing import stripe_post, stripe_sub_event

_n = iter(range(1, 1_000_000))


@pytest.fixture()
def fake(monkeypatch):
    """Stripe's charges, invoices and sessions, and the cancels asked for."""
    state: dict = {"charges": {}, "invoices": {}, "sessions": [], "canceled": []}

    def cancel(sub_id, **_):
        state["canceled"].append(sub_id)
        STRIPE_SUBS[sub_id] = dict(STRIPE_SUBS[sub_id], status="canceled")
        return STRIPE_SUBS[sub_id]

    monkeypatch.setattr(stripe.Charge, "retrieve", lambda cid, **_: state["charges"][cid])
    monkeypatch.setattr(stripe.Invoice, "retrieve", lambda iid, **_: state["invoices"][iid])
    monkeypatch.setattr(stripe.Subscription, "cancel", cancel)
    monkeypatch.setattr(stripe.checkout.Session, "list", lambda **k: {"data": state["sessions"]})
    return state


def _event(kind: str, obj: dict) -> dict:
    return {"id": f"evt_rv_{next(_n)}", "type": kind, "created": int(time.time()), "data": {"object": obj}}


def _subscribed(client, fake, latest="in_latest") -> tuple[dict, int]:
    h = signup(client)
    uid = client.get("/auth/me", headers=h).json()["id"]
    end = int(time.time()) + 30 * 86400
    assert stripe_post(client, stripe_sub_event("customer.subscription.created", uid, "active", end)).status_code == 200
    STRIPE_SUBS["sub_123"]["latest_invoice"] = latest
    for inv in ("in_latest", "in_older"):
        fake["invoices"][inv] = {"id": inv, "object": "invoice", "subscription": "sub_123"}
    fake["charges"]["ch_latest"] = {"id": "ch_latest", "invoice": "in_latest", "payment_intent": "pi_l", "refunded": True}
    fake["charges"]["ch_older"] = {"id": "ch_older", "invoice": "in_older", "payment_intent": "pi_o", "refunded": True}
    assert client.get("/auth/me", headers=h).json()["plan"] == "pro"
    return h, uid


def _status(event_id: str) -> str | None:
    with SessionLocal() as db:
        return db.scalar(select(BillingEvent.status).where(BillingEvent.event_id == event_id))


def test_a_dispute_ends_the_subscription(client, fake):
    h, _ = _subscribed(client, fake)
    ev = _event("charge.dispute.created", {"id": "dp_1", "object": "dispute", "charge": "ch_older"})
    assert stripe_post(client, ev).status_code == 200
    # Any dispute ends it, even on an older invoice.
    assert fake["canceled"] == ["sub_123"]
    assert client.get("/auth/me", headers=h).json()["plan"] == "free"
    assert _status(ev["id"]) == "applied"
    # A replay of the event, and a second dispute, cancel nothing more.
    assert stripe_post(client, ev).status_code == 200
    assert stripe_post(client, _event("charge.dispute.created", {"id": "dp_2", "charge": "ch_latest"})).status_code == 200
    assert fake["canceled"] == ["sub_123"]


def test_a_full_refund_of_the_latest_invoice_ends_it(client, fake):
    h, _ = _subscribed(client, fake)
    ev = _event("charge.refunded", {"id": "ch_latest", "object": "charge", "refunded": True})
    assert stripe_post(client, ev).status_code == 200
    assert fake["canceled"] == ["sub_123"]
    assert client.get("/auth/me", headers=h).json()["plan"] == "free"


def test_partial_and_older_refunds_change_nothing(client, fake):
    h, _ = _subscribed(client, fake)
    # A partial refund (Stripe's charge says refunded false), whatever the event claims.
    fake["charges"]["ch_latest"]["refunded"] = False
    partial = _event("charge.refunded", {"id": "ch_latest", "object": "charge", "refunded": True})
    assert stripe_post(client, partial).status_code == 200
    # A full refund of an older invoice: a goodwill refund of a past month.
    older = _event("charge.refunded", {"id": "ch_older", "object": "charge", "refunded": True})
    assert stripe_post(client, older).status_code == 200
    assert fake["canceled"] == []
    assert client.get("/auth/me", headers=h).json()["plan"] == "pro"
    assert _status(partial["id"]) == _status(older["id"]) == "ignored"


def test_a_subscription_already_ended_is_not_cancelled_again(client, fake):
    """Our own exits (withdrawal, cooling-off) cancel before they refund."""
    _subscribed(client, fake)
    STRIPE_SUBS["sub_123"]["status"] = "canceled"
    ev = _event("charge.refunded", {"id": "ch_latest", "object": "charge", "refunded": True})
    assert stripe_post(client, ev).status_code == 200
    assert fake["canceled"] == []


def test_a_charge_of_someone_elses_subscription_is_left_alone(client, fake):
    _subscribed(client, fake)
    fake["invoices"]["in_x"] = {"id": "in_x", "subscription": "sub_not_ours"}
    fake["charges"]["ch_x"] = {"id": "ch_x", "invoice": "in_x", "payment_intent": "pi_x", "refunded": True}
    ev = _event("charge.dispute.created", {"id": "dp_x", "charge": "ch_x"})
    assert stripe_post(client, ev).status_code == 200
    assert fake["canceled"] == [] and _status(ev["id"]) == "ignored"


def test_a_refunded_pack_gives_back_what_is_left(client, fake, monkeypatch):
    monkeypatch.setattr(get_settings(), "billing_provider", "stripe")
    monkeypatch.setattr(stripe.checkout.Session, "create", lambda **k: {"id": "cs_pack_rv", "url": "https://checkout.stripe.test/p"})
    p = Person(client, "pack-buyer@example.com")
    res = client.post("/account/ai/top-ups", json={"pack": "credits-5000", "currency": "USD", "consent": CONSENT}, headers=p.session)
    assert res.status_code == 201, res.text
    ref = res.json()["reference"]
    session = {
        "id": "cs_pack_rv", "object": "checkout.session", "mode": "payment", "client_reference_id": ref,
        "status": "complete", "payment_status": "paid", "amount_total": 900, "subscription": None,
        "invoice": None, "customer_details": {"address": {"country": "GB"}},
        "metadata": {"user_id": str(p.user_id), "reference": ref, "item": "ai_credits"},
    }
    assert stripe_post(client, _event("checkout.session.completed", session)).status_code == 200
    with SessionLocal() as db:
        user = db.get(User, p.user_id)
        row = credits.ensure(db, user)
        row.allowance_remaining = 0
        credits.spend(db, row, 1200, "turn-1", credits.clock.now())  # 1,200 of the pack used
        db.commit()
    fake["charges"]["ch_pack"] = {"id": "ch_pack", "invoice": None, "payment_intent": "pi_pack", "refunded": True}
    fake["sessions"] = [{"id": "cs_pack_rv"}]
    ev = _event("charge.refunded", {"id": "ch_pack", "object": "charge", "refunded": True})
    assert stripe_post(client, ev).status_code == 200
    assert stripe_post(client, _event("charge.dispute.created", {"id": "dp_p", "charge": "ch_pack"})).status_code == 200
    with SessionLocal() as db:
        top_up = db.get(AiTopUp, ref)
        assert top_up.state == "revoked"
        reversals = db.scalars(
            select(AiCreditLedger.delta).where(AiCreditLedger.account_id == p.user_id, AiCreditLedger.kind == "reversal")
        ).all()
    assert reversals == [-3800]  # what was left; the 1,200 spent stay spent; once
    assert client.get("/account/ai", headers=p.session).json()["balance"]["top_up_remaining"] == 0
    assert fake["canceled"] == []
