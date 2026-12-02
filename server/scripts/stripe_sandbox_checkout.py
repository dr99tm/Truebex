"""Drive one test checkout against the local Stripe sandbox API instance.

    cd X:\\truebex-api-sandbox
    X:\\Truebex\\server\\.venv\\Scripts\\python.exe X:\\Truebex\\server\\scripts\\stripe_sandbox_checkout.py open
    (pay on the printed Stripe Checkout page with a Stripe test card)
    X:\\Truebex\\server\\.venv\\Scripts\\python.exe X:\\Truebex\\server\\scripts\\stripe_sandbox_checkout.py check

`open` makes a new test account (an example.com address and a random password,
kept in `sandbox-checkout.json` in the current folder, never printed), opens a
checkout for one plan and prints the Checkout URL and our payment reference.
`check` prints what the API recorded for that payment: the payment row, the
subscription, the account's plan, and the Stripe events the webhook applied.

It only talks to an API on this machine (127.0.0.1 / localhost): the sandbox
instance of docs/billing/stripe.md, never api.truebex.com.
"""

import argparse
import json
import secrets
import sqlite3
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx

STATE = Path("sandbox-checkout.json")
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _client(api: str, token: str | None = None) -> httpx.Client:
    host = urlparse(api).hostname or ""
    if host not in LOCAL_HOSTS:
        raise SystemExit(f"{api} is not on this machine: this script only drives the local sandbox API")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return httpx.Client(base_url=api.rstrip("/"), headers=headers, timeout=60)


def cmd_open(args: argparse.Namespace) -> int:
    with _client(args.api) as c:
        plans = c.get("/billing/plans").raise_for_status().json()
        if plans.get("provider") != "stripe":
            raise SystemExit(f"/billing/plans answers provider {plans.get('provider')!r}, not 'stripe'")
        email = f"stripe-sandbox+{int(time.time())}@example.com"
        password = secrets.token_urlsafe(18)
        token = c.post("/auth/register", json={"email": email, "password": password}).raise_for_status().json()[
            "access_token"
        ]
    with _client(args.api, token) as c:
        body = {
            "tier": args.tier,
            "interval": args.interval,
            "currency": args.currency,
            "seats": args.seats,
            "consent": {"version": plans["rules"]["consent_version"], "accepted": True},
        }
        res = c.post("/billing/checkout", json=body)
        if res.status_code != 200:
            raise SystemExit(f"checkout answered {res.status_code}: {res.text[:500]}")
        out = res.json()
    STATE.write_text(
        json.dumps(
            {"api": args.api, "email": email, "password": password, "token": token, "reference": out["reference"]},
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"account    {email}")
    print(f"reference  {out['reference']} (founding: {out['founding']})")
    print(f"checkout   {out['url']}")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    state = json.loads(STATE.read_text(encoding="utf-8"))
    with _client(state["api"], state["token"]) as c:
        payment = c.get(f"/billing/payments/{state['reference']}").json()
        sub = c.get("/billing/subscription").json()
        me = c.get("/auth/me").json()
    print("payment     ", json.dumps(payment, default=str))
    print("subscription", json.dumps(sub, default=str))
    print(f"account plan {me.get('plan')!r} ({me.get('email')})")
    if args.db:
        with sqlite3.connect(args.db) as db:
            rows = db.execute(
                "SELECT type, status, received_at FROM billing_events "
                "WHERE provider = 'stripe' ORDER BY received_at"
            ).fetchall()
        print(f"stripe events applied: {len(rows)}")
        for row in rows:
            print("   ", *row)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_open = sub.add_parser("open", help="new test account + one checkout")
    p_open.add_argument("--api", default="http://127.0.0.1:8011")
    p_open.add_argument("--tier", default="pro")
    p_open.add_argument("--interval", default="month", choices=["month", "year"])
    p_open.add_argument("--currency", default="GBP")
    p_open.add_argument("--seats", type=int, default=1)
    p_check = sub.add_parser("check", help="what the API recorded")
    p_check.add_argument("--db", help="the sandbox SQLite file, to list the Stripe events applied")
    args = parser.parse_args(argv)
    return cmd_open(args) if args.cmd == "open" else cmd_check(args)


if __name__ == "__main__":
    sys.exit(main())
