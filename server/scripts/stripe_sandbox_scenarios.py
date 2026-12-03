"""Run the subscription life cycle against the local Stripe SANDBOX API instance.

    cd X:\\truebex-api-sandbox
    X:\\Truebex\\server\\.venv\\Scripts\\python.exe X:\\Truebex\\server\\scripts\\stripe_sandbox_scenarios.py point --webhook we_...
    X:\\Truebex\\server\\.venv\\Scripts\\python.exe X:\\Truebex\\server\\scripts\\stripe_sandbox_scenarios.py run [names...]
    X:\\Truebex\\server\\.venv\\Scripts\\python.exe X:\\Truebex\\server\\scripts\\stripe_sandbox_scenarios.py cleanup

Each scenario makes a new test account on the sandbox API and a Stripe test
clock, so months and years pass in minutes. The subscription is created
through the Stripe API with the metadata our own checkout writes (the checkout
itself is proven by stripe_sandbox_checkout.py), and from then on everything
happens as in production: Stripe bills, retries and cancels on the clock, its
signed webhooks reach the sandbox API through the tunnel, and the customer's
actions go through the API's own endpoints (/billing/change, /billing/cancel).
What the API recorded is read back from its database and /auth/me.

`point` moves the sandbox webhook destination to today's tunnel address
(tunnel-url.txt). `cleanup` deletes the test clocks this script made (their
customers and subscriptions go with them).

Guards: the key must be a test key (sk_test_ / rk_test_), the database the
sandbox's own file, and the API on this machine. Nothing is printed from the
key or the webhook secret.
"""

import argparse
import json
import secrets
import sqlite3
import sys
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx
import stripe

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import get_settings  # noqa: E402  (reads .env from the current folder)

API = "http://127.0.0.1:8011"
RESULTS = Path("scenario-results.json")
CLOCKS = Path("scenario-clocks.json")
WAIT_S = 150
DAY = 86400


# --- guards and plumbing ----------------------------------------------------------------------


def _settings():
    s = get_settings()
    key = s.stripe_secret_key or ""
    if not key.startswith(("sk_test_", "rk_test_")):
        raise SystemExit("STRIPE_SECRET_KEY is not a test key: this script runs against the sandbox only")
    if "truebex-api-sandbox" not in (s.database_url or ""):
        raise SystemExit("DATABASE_URL is not the sandbox database: run this from X:\\truebex-api-sandbox")
    return s


def _db_path(s) -> str:
    return s.database_url.split("sqlite:///", 1)[1]


def _client(token: str | None = None) -> httpx.Client:
    if (urlparse(API).hostname or "") not in {"127.0.0.1", "localhost"}:
        raise SystemExit("the API is not on this machine")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return httpx.Client(base_url=API, headers=headers, timeout=90)


def _wait(what: str, probe: Callable[[], object], timeout: float = WAIT_S) -> object:
    end = time.time() + timeout
    while True:
        got = probe()
        if got:
            return got
        if time.time() > end:
            raise TimeoutError(what)
        time.sleep(3)


class Run:
    """One scenario: its account, clock, subscription and checked steps."""

    def __init__(self, name: str, s, key: str):
        self.name, self.s, self.key = name, s, key
        self.steps: list[dict] = []
        self.db = _db_path(s)
        email = f"scenario-{name}+{int(time.time())}@example.com"
        with _client() as c:
            res = c.post("/auth/register", json={"email": email, "password": secrets.token_urlsafe(18)})
            res.raise_for_status()
            self.token = res.json()["access_token"]
        with sqlite3.connect(self.db) as db:
            self.user_id = db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()[0]
        self.clock = None
        self.customer = None
        self.sub_id = None

    # Stripe side
    def make_clock(self, country: str = "GB") -> None:
        self.clock = stripe.test_helpers.TestClock.create(
            api_key=self.key, frozen_time=int(time.time()), name=f"truebex scenario {self.name}"
        )
        known = json.loads(CLOCKS.read_text()) if CLOCKS.exists() else []
        CLOCKS.write_text(json.dumps(known + [self.clock["id"]]))
        addr = {"GB": {"line1": "1 Test Street", "city": "London", "postal_code": "SW1A 1AA", "country": "GB"},
                "DE": {"line1": "Teststrasse 1", "city": "Berlin", "postal_code": "10115", "country": "DE"}}[country]
        self.customer = stripe.Customer.create(
            api_key=self.key, test_clock=self.clock["id"], email=f"scenario-{self.name}@example.com", address=addr
        )
        self.set_card("pm_card_visa")

    def set_card(self, token: str) -> str:
        pm = stripe.PaymentMethod.attach(token, api_key=self.key, customer=self.customer["id"])
        stripe.Customer.modify(
            self.customer["id"], api_key=self.key, invoice_settings={"default_payment_method": pm["id"]}
        )
        if self.sub_id:
            stripe.Subscription.modify(self.sub_id, api_key=self.key, default_payment_method=pm["id"])
        return pm["id"]

    def price(self, tier: str, interval: str, currency: str) -> str:
        with sqlite3.connect(self.db) as db:
            row = db.execute(
                "SELECT provider_price_id FROM provider_prices WHERE provider='stripe' AND tier=? AND interval=?"
                " AND currency=? AND founding=0 AND active=1",
                (tier, interval, currency),
            ).fetchone()
        if not row:
            raise SystemExit(f"no sandbox price for {tier}/{interval}/{currency}: run sync_prices first")
        return row[0]

    def subscribe(self, tier: str, interval: str, currency: str, seats: int = 1) -> None:
        reference = f"scn_{secrets.token_hex(8)}"
        meta = {"user_id": str(self.user_id), "plan": tier, "interval": interval, "reference": reference,
                "founding": "0"}
        sub = stripe.Subscription.create(
            api_key=self.key,
            customer=self.customer["id"],
            items=[{"price": self.price(tier, interval, currency), "quantity": seats}],
            metadata=meta,
        )
        self.sub_id = sub["id"]

    def advance(self, seconds: int) -> None:
        clock = stripe.test_helpers.TestClock.retrieve(self.clock["id"], api_key=self.key)
        target = int(clock["frozen_time"]) + seconds
        stripe.test_helpers.TestClock.advance(self.clock["id"], api_key=self.key, frozen_time=target)
        _wait(
            "test clock ready",
            lambda: stripe.test_helpers.TestClock.retrieve(self.clock["id"], api_key=self.key)["status"] == "ready",
            300,
        )

    def period_end(self) -> int:
        sub = stripe.Subscription.retrieve(self.sub_id, api_key=self.key)
        end = sub.get("current_period_end")
        if end is None:
            end = sub["items"]["data"][0]["current_period_end"]
        return int(end)

    def clock_now(self) -> int:
        return int(stripe.test_helpers.TestClock.retrieve(self.clock["id"], api_key=self.key)["frozen_time"])

    def advance_past_period_end(self, hours: int = 3) -> None:
        self.advance(self.period_end() - self.clock_now() + hours * 3600)

    # our side
    def row(self) -> dict | None:
        with sqlite3.connect(self.db) as db:
            db.row_factory = sqlite3.Row
            r = db.execute(
                "SELECT * FROM subscriptions WHERE provider='stripe' AND provider_subscription_id=?", (self.sub_id,)
            ).fetchone()
        return dict(r) if r else None

    def plan(self) -> str:
        with _client(self.token) as c:
            return c.get("/auth/me").raise_for_status().json().get("plan")

    def api(self, method: str, path: str, body: dict | None = None) -> httpx.Response:
        with _client(self.token) as c:
            return c.request(method, path, json=body)

    def wait_row(self, what: str, test: Callable[[dict], bool], timeout: float = WAIT_S) -> dict:
        return _wait(what, lambda: (r := self.row()) is not None and test(r) and r, timeout)

    def check(self, step: str, expected: object, got: object) -> bool:
        ok = expected == got
        self.steps.append({"step": step, "expected": expected, "got": got, "ok": ok})
        print(f"  [{'ok' if ok else 'FAIL'}] {step}: expected {expected!r}, got {got!r}", flush=True)
        return ok

    def note(self, step: str, got: object) -> None:
        self.steps.append({"step": step, "expected": None, "got": got, "ok": None})
        print(f"  [note] {step}: {got!r}", flush=True)


# --- scenarios ----------------------------------------------------------------------------------


def sc_monthly_renewal(r: Run) -> None:
    """Pro monthly: starts, renews twice on the card, stays Pro, renewal recorded."""
    r.make_clock()
    r.subscribe("pro", "month", "GBP")
    row = r.wait_row("subscription mirrored", lambda x: x["status"] == "active")
    r.check("new subscription mirrored", ("pro", "active", "month", "GBP"), (row["plan"], row["status"], row["interval"], row["currency"]))
    r.check("account plan after start", "pro", r.plan())
    for n in (1, 2):
        before = r.row()
        r.advance_past_period_end()
        row = r.wait_row(
            f"renewal {n} recorded",
            lambda x: x["renewal_charge_id"] != before["renewal_charge_id"]
            and x["current_period_end"] != before["current_period_end"],
        )
        inv = stripe.Invoice.retrieve(row["renewal_charge_id"], api_key=r.key)
        r.check(f"renewal {n}: invoice paid", ("paid", "subscription_cycle"), (inv["status"], inv["billing_reason"]))
        r.check(f"renewal {n}: subscription still active", "active", row["status"])
        r.check(f"renewal {n}: account plan", "pro", r.plan())


def sc_failed_renewal_recovery(r: Run) -> None:
    """The renewal card is declined: past_due (plan drops to Free at once), the
    customer pays with a new card, the plan comes back."""
    r.make_clock()
    r.subscribe("pro", "month", "GBP")
    r.wait_row("subscription mirrored", lambda x: x["status"] == "active")
    r.check("account plan after start", "pro", r.plan())
    r.set_card("pm_card_chargeCustomerFail")
    r.advance_past_period_end()
    row = r.wait_row("past_due mirrored", lambda x: x["status"] == "past_due")
    r.check("declined renewal: our status", "past_due", row["status"])
    r.check("declined renewal: account plan", "free", r.plan())
    stripe_sub = stripe.Subscription.retrieve(r.sub_id, api_key=r.key)
    r.check("declined renewal: Stripe status", "past_due", stripe_sub["status"])
    sub_page = r.api("GET", "/billing/subscription").json()
    r.note("declined renewal: /billing/subscription status", sub_page.get("status"))
    portal = r.api("POST", "/billing/portal", {})
    r.check("declined renewal: portal still opens (to fix the card)", 200, portal.status_code)
    r.set_card("pm_card_visa")
    stripe.Invoice.pay(stripe_sub["latest_invoice"], api_key=r.key)
    row = r.wait_row("active again", lambda x: x["status"] == "active")
    r.check("card fixed and invoice paid: our status", "active", row["status"])
    r.check("card fixed: account plan", "pro", r.plan())
    r.check("card fixed: renewal recorded", True, bool(row["renewal_charge_id"]))


def sc_retries_exhausted(r: Run) -> None:
    """The card keeps failing: Stripe's retries run out and the subscription ends
    (or goes unpaid, by the account's setting); the plan stays Free."""
    r.make_clock()
    r.subscribe("pro", "month", "GBP")
    r.wait_row("subscription mirrored", lambda x: x["status"] == "active")
    r.set_card("pm_card_chargeCustomerFail")
    r.advance_past_period_end()
    r.wait_row("past_due mirrored", lambda x: x["status"] == "past_due")
    for _ in range(3):  # Smart Retries run for up to a few weeks
        r.advance(14 * DAY)
        st = stripe.Subscription.retrieve(r.sub_id, api_key=r.key)["status"]
        if st in ("canceled", "unpaid"):
            break
    r.note("Stripe status after the retries", st)
    row = r.wait_row("final state mirrored", lambda x: x["status"] in ("canceled", "past_due"))
    r.check("retries exhausted: our status", "canceled" if st == "canceled" else "past_due", row["status"])
    r.check("retries exhausted: account plan", "free", r.plan())


def sc_cancel_at_period_end(r: Run) -> None:
    """Cancel in Billing: Pro until the end of the paid month, then Free, no refund."""
    r.make_clock()
    r.subscribe("pro", "month", "GBP")
    r.wait_row("subscription mirrored", lambda x: x["status"] == "active")
    res = r.api("POST", "/billing/cancel", {"confirm": True})
    r.check("POST /billing/cancel", 200, res.status_code)
    r.note("exit", res.json())
    row = r.wait_row("cancel_at_period_end mirrored", lambda x: x["cancel_at_period_end"])
    r.check("after cancel: still active until the period end", ("active", 1), (row["status"], row["cancel_at_period_end"]))
    r.check("after cancel: account plan", "pro", r.plan())
    again = r.api("POST", "/billing/cancel", {"confirm": True})
    r.check("second cancel refused", 409, again.status_code)
    r.advance_past_period_end()
    row = r.wait_row("canceled at the period end", lambda x: x["status"] == "canceled")
    r.check("period over: our status", "canceled", row["status"])
    r.check("period over: account plan", "free", r.plan())
    invs = stripe.Invoice.list(api_key=r.key, subscription=r.sub_id, limit=10)["data"]
    r.check("period over: no renewal invoice", 1, len(invs))


def sc_portal_style_resume(r: Run) -> None:
    """Cancel, then change one's mind before the end (as in Stripe's portal): renews normally."""
    r.make_clock()
    r.subscribe("pro", "month", "GBP")
    r.wait_row("subscription mirrored", lambda x: x["status"] == "active")
    r.api("POST", "/billing/cancel", {"confirm": True})
    r.wait_row("cancel_at_period_end mirrored", lambda x: x["cancel_at_period_end"])
    stripe.Subscription.modify(r.sub_id, api_key=r.key, cancel_at_period_end=False)
    row = r.wait_row("resumed", lambda x: not x["cancel_at_period_end"])
    r.check("resumed: cancel_at_period_end cleared", 0, row["cancel_at_period_end"])
    r.advance_past_period_end()
    row = r.wait_row("renewed", lambda x: x["renewal_charge_id"])
    r.check("resumed: renews and stays Pro", ("active", "pro"), (row["status"], r.plan()))


def sc_upgrade_downgrade(r: Run) -> None:
    """Pro monthly -> Pro annual -> Team annual (seats) -> Pro annual, prorated, through /billing/change and /billing/seats."""
    r.make_clock()
    r.subscribe("pro", "month", "GBP")
    r.wait_row("subscription mirrored", lambda x: x["status"] == "active")
    res = r.api("POST", "/billing/change", {"interval": "year"})
    r.check("POST /billing/change to annual", 200, res.status_code)
    row = r.wait_row("annual mirrored", lambda x: x["interval"] == "year")
    r.check("annual: plan and interval", ("pro", "year"), (row["plan"], row["interval"]))
    res = r.api("POST", "/billing/change", {"tier": "team"})
    r.check("POST /billing/change to team", 200, res.status_code)
    row = r.wait_row("team mirrored", lambda x: x["plan"] == "team")
    r.check("team: plan and account plan", ("team", "team"), (row["plan"], r.plan()))
    r.note("team: seats after the move", row["seats"])
    res = r.api("POST", "/billing/seats", {"seats": row["seats"] + 2})
    r.check("POST /billing/seats (+2)", 200, res.status_code)
    if res.status_code == 200:
        r.wait_row("seats mirrored", lambda x: x["seats"] == row["seats"] + 2)
        r.check("seats mirrored", row["seats"] + 2, r.row()["seats"])
    res = r.api("POST", "/billing/change", {"tier": "pro"})
    r.check("POST /billing/change back to pro", 200, res.status_code)
    row = r.wait_row("pro mirrored", lambda x: x["plan"] == "pro")
    r.check("downgraded: plan, seats", ("pro", 1), (row["plan"], row["seats"]))
    invs = stripe.Invoice.list(api_key=r.key, subscription=r.sub_id, limit=10)["data"]
    r.note("invoices (reason, total, status)", [(i["billing_reason"], i["total"], i["status"]) for i in invs])
    r.check("every invoice paid or zero", True, all(i["status"] == "paid" for i in invs))


def sc_annual_cooling_off(r: Run) -> None:
    """Pro annual renews after a year; within 14 days the customer cancels with a
    refund (DMCC renewal cooling-off, needs SUBSCRIPTION_NOTICES_ENABLED)."""
    r.make_clock()
    r.subscribe("pro", "year", "GBP")
    r.wait_row("subscription mirrored", lambda x: x["status"] == "active")
    r.advance_past_period_end()
    row = r.wait_row("annual renewal recorded", lambda x: x["renewal_charge_id"])
    r.check("annual renewal: account plan", "pro", r.plan())
    page = r.api("GET", "/billing/subscription").json()
    r.note("cooling-off offered until", page.get("cooling_off_until") or page.get("exits") or "(not in the page)")
    res = r.api("POST", "/billing/cancel", {"confirm": True, "refund": True})
    r.check("POST /billing/cancel with refund", 200, res.status_code)
    out = res.json() if res.status_code == 200 else {"error": res.text[:300]}
    r.note("exit", out)
    if res.status_code != 200:
        return
    r.check("refund made (exit status)", "done", out.get("status"))
    row = r.wait_row("canceled", lambda x: x["status"] == "canceled")
    r.check("cooling-off: our status", "canceled", row["status"])
    r.check("cooling-off: account plan", "free", r.plan())
    inv = stripe.Invoice.retrieve(row["renewal_charge_id"], api_key=r.key)
    refunds = stripe.Refund.list(api_key=r.key, payment_intent=inv["payment_intent"])["data"]
    r.check("Stripe refund on the renewal", True, bool(refunds) and refunds[0]["status"] == "succeeded")
    r.note("refunded / paid (minor units)", (sum(x["amount"] for x in refunds), inv["amount_paid"]))


def sc_manual_refund(r: Run) -> None:
    """The terms' own refund (new annual plan, asked by e-mail within 14 days):
    the owner refunds the payment in full in Stripe's dashboard, and the plan ends."""
    r.make_clock()
    r.subscribe("pro", "year", "GBP")
    r.wait_row("subscription mirrored", lambda x: x["status"] == "active")
    sub = stripe.Subscription.retrieve(r.sub_id, api_key=r.key)
    inv = stripe.Invoice.retrieve(sub["latest_invoice"], api_key=r.key)
    stripe.Refund.create(api_key=r.key, payment_intent=inv["payment_intent"], reason="requested_by_customer")
    row = r.wait_row("canceled by the refund", lambda x: x["status"] == "canceled")
    r.check("full refund: our status", "canceled", row["status"])
    r.check("full refund: account plan", "free", r.plan())
    r.check("full refund: Stripe subscription", "canceled", stripe.Subscription.retrieve(r.sub_id, api_key=r.key)["status"])


def sc_partial_refund(r: Run) -> None:
    """A goodwill partial refund in Stripe's dashboard: the plan stays."""
    r.make_clock()
    r.subscribe("pro", "month", "GBP")
    r.wait_row("subscription mirrored", lambda x: x["status"] == "active")
    sub = stripe.Subscription.retrieve(r.sub_id, api_key=r.key)
    inv = stripe.Invoice.retrieve(sub["latest_invoice"], api_key=r.key)
    stripe.Refund.create(api_key=r.key, payment_intent=inv["payment_intent"], amount=500, reason="requested_by_customer")
    time.sleep(25)
    r.check("partial refund: our status", "active", r.row()["status"])
    r.check("partial refund: account plan", "pro", r.plan())


def sc_dispute(r: Run) -> None:
    """A chargeback (card pm_card_createDispute): what happens to the plan."""
    r.make_clock()
    r.subscribe("pro", "month", "GBP")
    r.set_card("pm_card_createDispute")
    # The first invoice was paid with the normal card; pay a fresh one-off on the dispute card.
    r.advance_past_period_end()
    r.wait_row("renewal recorded", lambda x: x["renewal_charge_id"])
    inv = stripe.Invoice.retrieve(r.row()["renewal_charge_id"], api_key=r.key)
    _wait("dispute opened", lambda: stripe.Charge.retrieve(inv["charge"], api_key=r.key).get("disputed"), 120)
    r.note("renewal charge disputed", True)
    time.sleep(20)
    row = r.row()
    r.check("dispute open: subscription", "canceled", row["status"])
    r.check("dispute open: account plan", "free", r.plan())


def sc_checkout_expired(r: Run) -> None:
    """A checkout left unpaid: Stripe expires the session, our payment row is cancelled, no plan."""
    res = r.api("POST", "/billing/checkout", {"tier": "pro", "interval": "month", "currency": "GBP", "seats": 1,
                                              "consent": {"version": _consent(), "accepted": True}})
    r.check("POST /billing/checkout", 200, res.status_code)
    ref = res.json()["reference"]
    with sqlite3.connect(r.db) as db:
        session_id = db.execute("SELECT provider_ref FROM payments WHERE reference=?", (ref,)).fetchone()[0]
    stripe.checkout.Session.expire(session_id, api_key=r.key)
    status = _wait("payment cancelled", lambda: (p := r.api("GET", f"/billing/payments/{ref}").json()).get("status") == "canceled" and p["status"], 120)
    r.check("expired checkout: payment status", "canceled", status)
    r.check("expired checkout: account plan", "free", r.plan())


def sc_webhook_guards(r: Run) -> None:
    """Forged and replayed webhooks are refused or ignored."""
    url = Path("tunnel-url.txt").read_text().strip().rstrip("/") + "/billing/webhooks/stripe"
    body = json.dumps({"id": "evt_forged", "type": "customer.subscription.created",
                       "data": {"object": {"id": "sub_forged", "metadata": {"user_id": str(r.user_id), "plan": "pro"}}}})
    with httpx.Client(timeout=30) as c:
        unsigned = c.post(url, content=body, headers={"Content-Type": "application/json"})
        forged = c.post(url, content=body, headers={"Content-Type": "application/json",
                                                     "Stripe-Signature": f"t={int(time.time())},v1={'0' * 64}"})
    r.check("unsigned webhook", 400, unsigned.status_code)
    r.check("forged signature", 400, forged.status_code)
    r.check("account plan after forged events", "free", r.plan())
    with sqlite3.connect(r.db) as db:
        dupes = db.execute(
            "SELECT COUNT(*) FROM (SELECT event_id FROM billing_events WHERE provider='stripe' GROUP BY event_id HAVING COUNT(*) > 1)"
        ).fetchone()[0]
    r.check("no Stripe event applied twice", 0, dupes)


SCENARIOS: dict[str, Callable[[Run], None]] = {
    "monthly_renewal": sc_monthly_renewal,
    "failed_renewal_recovery": sc_failed_renewal_recovery,
    "retries_exhausted": sc_retries_exhausted,
    "cancel_at_period_end": sc_cancel_at_period_end,
    "cancel_then_resume": sc_portal_style_resume,
    "upgrade_downgrade": sc_upgrade_downgrade,
    "annual_cooling_off": sc_annual_cooling_off,
    "manual_refund": sc_manual_refund,
    "partial_refund": sc_partial_refund,
    "dispute": sc_dispute,
    "checkout_expired": sc_checkout_expired,
    "webhook_guards": sc_webhook_guards,
}


def _consent() -> str:
    with _client() as c:
        return c.get("/billing/plans").raise_for_status().json()["rules"]["consent_version"]


# --- commands ---------------------------------------------------------------------------------------


def cmd_run(names: list[str]) -> int:
    s = _settings()
    key = s.stripe_secret_key
    with _client() as c:
        if c.get("/billing/plans").json().get("provider") != "stripe":
            raise SystemExit("the sandbox API does not answer provider stripe")
    results = json.loads(RESULTS.read_text()) if RESULTS.exists() else {}
    for name in names or list(SCENARIOS):
        print(f"== {name}: {SCENARIOS[name].__doc__.strip().splitlines()[0]}", flush=True)
        r = Run(name, s, key)
        error = None
        try:
            SCENARIOS[name](r)
        except Exception as exc:  # noqa: BLE001 - recorded and reported
            error = f"{type(exc).__name__}: {str(exc)[:300]}"
            print(f"  [ERROR] {error}", flush=True)
        results[name] = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "user_id": r.user_id,
                         "subscription": r.sub_id, "clock": r.clock["id"] if r.clock else None,
                         "steps": r.steps, "error": error}
        RESULTS.write_text(json.dumps(results, indent=2, default=str))
    bad = [n for n, v in results.items() if v["error"] or any(st["ok"] is False for st in v["steps"])]
    print(f"\n{len(results)} scenarios recorded; not as expected: {', '.join(bad) or 'none'}")
    return 0


# The events the API handles (stripe_provider.handle_webhook); the live destination takes the same.
WEBHOOK_EVENTS = [
    "checkout.session.completed", "checkout.session.expired",
    "customer.subscription.created", "customer.subscription.updated", "customer.subscription.deleted",
    "customer.subscription.paused", "customer.subscription.resumed",
    "invoice.paid", "charge.refunded", "charge.dispute.created",
]


def cmd_point(webhook: str) -> int:
    s = _settings()
    url = Path("tunnel-url.txt").read_text().strip().rstrip("/") + "/billing/webhooks/stripe"
    ep = stripe.WebhookEndpoint.modify(webhook, api_key=s.stripe_secret_key, url=url, enabled_events=WEBHOOK_EVENTS)
    print(f"{webhook} -> {ep['url']} ({ep['status']}; {len(ep['enabled_events'])} events)")
    return 0


def cmd_cleanup() -> int:
    s = _settings()
    for cid in json.loads(CLOCKS.read_text()) if CLOCKS.exists() else []:
        try:
            stripe.test_helpers.TestClock.delete(cid, api_key=s.stripe_secret_key)
            print("deleted", cid)
        except stripe.InvalidRequestError as exc:
            print("skip", cid, exc.user_message)
    CLOCKS.unlink(missing_ok=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run")
    run.add_argument("names", nargs="*", help=", ".join(SCENARIOS))
    point = sub.add_parser("point")
    point.add_argument("--webhook", required=True)
    sub.add_parser("cleanup")
    args = p.parse_args(argv)
    if args.cmd == "run":
        unknown = [n for n in args.names if n not in SCENARIOS]
        if unknown:
            p.error(f"unknown scenario(s): {', '.join(unknown)}; known: {', '.join(SCENARIOS)}")
        return cmd_run(args.names)
    if args.cmd == "point":
        return cmd_point(args.webhook)
    return cmd_cleanup()


if __name__ == "__main__":
    sys.exit(main())
