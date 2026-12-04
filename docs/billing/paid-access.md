# Paid access: how it is stored, how it is protected, what is still open

Written 2026-12-03 from a review of `server/app` and the sandbox runs in `docs/billing/stripe.md`. Billing is off in
production on that date (`/billing/plans` answers `provider: null`), so nothing below can be used against the live
API today; it all applies from the day the Stripe keys go in.

## Where a plan lives (the database)

The API has no migration tool: `app/database.py _migrate` adds new columns at start-up. The billing tables:

| Table | Holds | Key columns |
|---|---|---|
| `subscriptions` | **the source of truth for a plan** | `user_id`, `plan`, `provider` (stripe, paddle, wayl, trial, manual), `status`, `current_period_end`, `cancel_at_period_end`, `seats`, `interval`, `currency`, `founding`, `provider_subscription_id` (unique per provider), `provider_customer_id`, `provider_price_id`, `last_event_at`, `organisation_id`, `renewed_at`, `renewal_charge_id` |
| `users` | `plan` is only a cache of the above; `is_admin`; `trial_used_at`; `email_verified_at` | |
| `payments` | one row per checkout | `reference` (unique, sent to Stripe as `client_reference_id`), `provider_ref` (the Checkout Session id), `plan`, `amount`, `currency`, `status`, `paid_at`, `invoice_id`, `provider_subscription_id`, `country`, `business`, consent columns |
| `provider_prices` | the prices `sync_prices.py` made at Stripe | `provider_price_id` (unique), `tier`, `interval`, `currency`, `amount_minor`, `founding`, `active` |
| `billing_events` | every provider event applied once | `provider` + `event_id` (unique), `type`, `status` (applied, ignored, skipped) |
| `subscription_exits`, `subscription_notices` | cancellations, refunds, withdrawals and reminders (UK DMCC, EU withdrawal) | |
| `founding_reservations` | the 300 founding places and their 30-minute holds | |
| `ai_balances`, `ai_credit_ledger`, `ai_top_ups` | AI credits: monthly allowance, bought packs, every movement (unique per account, kind, bucket, reference) | |
| `render_overage_caps`, `overage_charges`, `meter_daily` | render units beyond the plan | |
| `devices`, `trial_fingerprints`, `seat_assignments`, `floating_leases` | desktop licences, trials and organisation seats | |
| `market_orders`, `commissions`, `suppliers`, `listing_subscriptions` | the marketplace | |

## How paid access is protected

1. **Only Stripe's verified word changes a plan.** A plan is written only from a signed Stripe webhook (signature
   checked, events de-duplicated by id, five-minute timestamp window) or from the server asking Stripe's API itself
   (the return-page refresh, the daily reconcile). The success page, the browser and the desktop app never grant
   anything.
2. **The server picks the price.** The browser names only tier, interval, currency and seats; the amount comes from
   `catalogue.json` and the Stripe price id from `provider_prices`. What a subscription is worth is read back from
   the price id Stripe says was paid, not from anything the buyer sent.
3. **A plan is live only while `status` is `active` and `current_period_end` is in the future.** Past due, unpaid,
   paused and cancelled lose paid access at once (no grace period).
4. **Every paid feature checks on the server**, through `orgs/seats.seat_source(user)` (personal plan, trial, or an
   organisation seat): renders (`render/quotas.py`), analysis (`analysis/submit.py`), AI (`ai/proxy.py`,
   `ai/credits.py`), cloud projects (`projects/quotas.py`), API key quotas (`deps.py`).
5. **The desktop licence** is an Ed25519-signed document (the private seed only in `server/.env`), bound to the
   device and its fingerprint, refreshed every 24 hours, valid offline for 14 days (2 hours for a floating seat). A
   free account cannot mint one; a trial can only be Pro.
6. **What a trial and a floating seat may use on the server** (2026-12-03, `licence/seats.usage_plan`): the
   seat's features and desktop document are unchanged, but a trial's metered allowances wait for a verified e-mail
   address and are smaller than Pro's, and a floating seat's members share their pool's allowances. An address is
   verified by the link mailed at sign-up (`/verify-email/`, or "Send the link again" on the dashboard), a Google
   sign-in, a password reset or a support code. The link is signed for that purpose only (`email_verify.py`).
7. **Refunds and chargebacks end what they paid for** (added 2026-12-03, `stripe_provider._revoke`): a dispute, or a
   full refund of the latest payment, cancels the subscription at Stripe; a refunded or disputed AI credit pack gives
   back what is left of it.

Checked and ruled out by the review: changing the price, amount, currency or seats; pointing a checkout at another
account; a session paid "later" (async methods) granting before payment; forged or replayed webhooks (also proven
live in the sandbox); admin routes without an admin; forging or extending a licence; crediting a pack twice;
marketplace orders without payment.

## What is still open (security review, 2026-12-03)

| # | Severity | Issue | Status |
|---|---|---|---|
| 1 | High | **Floating Team seats**: every member set to "floating" got the Team allowances on the server (AI credits, render units, cloud quota) even without holding a lease, and there is no limit on floating members. One 2-seat Team could cover any number of people. | **Fixed** 2026-12-03 (owner: "Yes, fix both"): floating members share the pool. Each gets the tier's allowance x floating seats / floating members, so adding members never adds credits, units or storage. Still open, medium: reassigning a *named* seat to a new account each month gives each new account a fresh monthly allowance. |
| 2 | High | **Repeat Pro trials**: a new e-mail (no verification, no rate limit) plus a made-up device fingerprint gave a fresh 14-day Pro trial with AI credits and render units, as often as wanted. | **Fixed** 2026-12-03: a trial's AI credits, cloud render units, cloud projects and storage are 0 until the address is verified, then 500 credits and 30 units a month (`TRIAL_AI_CREDITS`, `TRIAL_CLOUD_CU`; Pro has 2,000 and 120) with Pro's projects and storage. The trial still unlocks the desktop features: the app's contract (licence-api 5.6) is unchanged. |
| 3 | Medium | Refunds and chargebacks never removed anything. | **Fixed** 2026-12-03 (Stripe); Paddle's `adjustment.*` events are still not handled |
| 4 | Medium | Render overage: any Team member can raise the organisation's overage cap; a hand-granted (`manual`) organisation is never charged; usage of a subscription cancelled before the monthly charge run is never invoiced. | Open |
| 5 | Medium | Paddle (only if its keys are ever set): a buyer can open Paddle checkout on any of our price ids, a founding price included, outside our checkout. | Safe while the Paddle keys stay empty (they are) |
| 6 | Low | After a cancel or refund the desktop licence stays valid offline for up to 14 days; removing and re-adding devices keeps several machines on 14-day licences. | Open |
| 7 | Low | Render and AI allowances can be overrun slightly by requests sent at the same moment (no lock on the check). | Open |
| 8 | Low | By design: a website session or API key can keep syncing existing cloud projects after a downgrade (only new snapshots are blocked). | By design |
| 9 | Low | A cancelled marketplace order's Stripe session is not expired, so a buyer could still pay it (the payment is then refused, which harms the buyer, not us); a promotion code made in Stripe applies to any plan. | Open |

Other things the runs showed:

- **No grace on a declined renewal** (the owner's decision, 2026-12-04). The plan drops to Free the moment the
  renewal card is declined, and comes back when the card is fixed. Stripe retries for about three weeks, then
  cancels. Since 2026-12-04 Stripe also emails the customer when a card payment fails, with a link to Stripe's own
  page for updating the card (live and sandbox: Settings, Billing, Subscriptions and emails).
- **A downgrade's credit stays in Stripe.** Moving down (Team to Pro) leaves the difference as a credit on the
  customer's Stripe balance, used against later invoices, not a refund to the card.
- **Refunded payments stay `paid`** in `payments.status` and in the payment history; the refund shows in Stripe and
  in `subscription_exits`.
- **The `anthropic` package is missing** from `server/.venv` (it is in `requirements.txt`). Two AI tests fail on
  this PC for that reason, and the production API runs from the same environment.
