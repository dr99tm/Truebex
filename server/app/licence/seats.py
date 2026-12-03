"""Which seat a user holds, and so which tier their devices get.

`seat_source(db, user)` is the one function every entitlement goes through.
PF1 knows personal seats (the user's own live subscription), the trial and
Free; PF3 extends it with named and floating seats from organisations,
picking the best by tier rank. Callers look it up as `seats.seat_source` at
call time, so a test (or PF3) can swap it.
"""

from dataclasses import dataclass, replace
from datetime import datetime

from sqlalchemy.orm import Session

from ..billing.service import TRIAL_PROVIDER, effective_plan, live_subscription
from ..billing.service import seats_assigned as subscription_seats
from ..config import get_settings
from ..models import Subscription, User
from ..plans import Plan, get_plan
from . import clock

# Prepaid periods that end unless paid again: the entitlement may not outlive
# them (contract §6.1). Stripe renews by itself, so its period end is shown
# ("Renews on") but does not cut the document short.
FIXED_TERM_PROVIDERS = {TRIAL_PROVIDER, "wayl"}


@dataclass(frozen=True)
class Seat:
    kind: str  # free | personal | trial | named | floating
    plan: str  # tier id from catalogue.json
    devices_limit: int | None
    org_id: str | None = None
    org_name: str | None = None
    # The hard end of a trial or fixed term (caps expires_at), else None.
    ends_at: datetime | None = None
    # current_period_end of the live subscription, for display only.
    period_end: datetime | None = None
    seats_total: int = 1
    seats_assigned: int = 1
    subscription: Subscription | None = None


def personal_seat(db: Session, user: User) -> Seat:
    """The user's own seat: their live subscription, the trial, or Free."""
    plan_id = effective_plan(db, user)
    tier = get_plan(plan_id)
    limit = tier.limits.get("devices")
    sub = live_subscription(db, user)
    if sub is None or sub.plan != plan_id:
        if plan_id == "free":
            return Seat(kind="free", plan="free", devices_limit=limit)
        # "enterprise" assigned by hand, outranking any subscription row.
        return Seat(kind="personal", plan=tier.id, devices_limit=limit)
    period_end = clock.aware(sub.current_period_end)
    kind = "trial" if sub.provider == TRIAL_PROVIDER else "personal"
    return Seat(
        kind=kind,
        plan=tier.id,
        devices_limit=limit,
        ends_at=period_end if sub.provider in FIXED_TERM_PROVIDERS else None,
        period_end=period_end,
        seats_total=sub.seats or 1,
        seats_assigned=subscription_seats(db, sub),
        subscription=sub,
    )


# --- PF3: named and floating seats from organisations ------------------------------


def seat_source(db: Session, user: User) -> Seat:
    """The best seat the user holds, by tier rank: their own (personal, trial
    or Free) or a named or floating seat of an organisation they belong to.
    No lease is taken here; `claim` does that for a device."""
    from ..orgs import seats as org_seats

    return org_seats.best_seat(db, user, personal_seat(db, user))


def claim(db: Session, user: User, device, seat: Seat, now: datetime, *, when_full: str = "raise") -> Seat:
    """Make `seat` this device's: a floating seat takes or renews a lease
    (409 `no_seat_available` when the pool is full and nothing else is held,
    or the personal seat with when_full="free"); any other seat hands back the
    device's leases."""
    from ..orgs import seats as org_seats

    return org_seats.claim(db, user, device, seat, now, when_full=when_full)


# --- what the holder may use on the server (2026-12-03) -----------------------------

# The allowances that cost money on the server: AI credits, cloud render units,
# cloud projects and cloud storage. A trial and a floating seat get their own.
METERED = ("ai_credits_month", "cloud_cu_month", "cloud_projects", "cloud_bytes")

VERIFY_FIRST = (
    "Verify your e-mail address to use the trial's AI credits, cloud rendering and cloud projects. "
    "We sent you a link; you can ask for a new one on your dashboard."
)


def _resolved(plan: Plan, key: str) -> int | None:
    """The tier's own number for a metered key, placeholders included."""
    from ..ai import credits
    from ..projects import quotas as project_quotas
    from ..render import quotas as render_quotas

    if key == "ai_credits_month":
        return credits.allowance_for(plan)
    if key == "cloud_cu_month":
        return render_quotas.allowance(plan)
    return project_quotas.limit(plan, key)


def _with(plan: Plan, values: dict[str, int | None], held_back: str | None = None) -> Plan:
    return replace(
        plan,
        limits={**plan.limits, **values},
        final_limits=plan.final_limits | frozenset(values),
        held_back=held_back,
    )


def trial_plan(plan: Plan, user: User) -> Plan:
    """A trial unlocks the tier's features, but its server allowances are its
    own: none before the account's e-mail address is verified (a new address
    and a made-up device would otherwise mint a fresh allowance each time),
    then TRIAL_AI_CREDITS and TRIAL_CLOUD_CU a month and the tier's cloud
    projects and storage."""
    s = get_settings()
    if user.email_verified_at is None and s.trial_needs_verified_email:
        return _with(plan, {key: 0 for key in METERED}, VERIFY_FIRST)
    return _with(plan, {"ai_credits_month": int(s.trial_ai_credits), "cloud_cu_month": int(s.trial_cloud_cu)})


def floating_share(db: Session, plan: Plan, org_id: str | None) -> Plan:
    """A floating seat is shared: its members together get the pool's
    allowances (the tier's, times the floating seats), split evenly, so
    adding members never adds AI credits, render units or storage."""
    from ..orgs import models as org_models
    from ..orgs import seats as org_seats

    org = db.get(org_models.Organisation, org_id) if org_id else None
    if org is None:
        return plan
    p = org_seats.pool(db, org, clock.now())
    members = max(1, p.floating_members)
    if p.floating_total <= 0 or members <= p.floating_total:
        return plan
    values = {}
    for key in METERED:
        full = _resolved(plan, key)
        values[key] = None if full is None else (full * p.floating_total) // members
    return _with(plan, values)


def usage_plan(db: Session, user: User) -> Plan:
    """The tier whose server allowances the user gets now: their seat's
    (seat_source), with a trial's own allowances (trial_plan) and a floating
    seat's share of its pool (floating_share). Features and the desktop
    document are unchanged: those stay with seat_source."""
    seat = seat_source(db, user)
    plan = get_plan(seat.plan)
    if seat.kind == "trial":
        return trial_plan(plan, user)
    if seat.kind == "floating":
        return floating_share(db, plan, seat.org_id)
    return plan
