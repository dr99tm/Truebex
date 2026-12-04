# Stripe: sandbox and going live

TRUEBEX LTD sells the plans through Stripe (`BILLING_PROVIDER=stripe`). The code is `server/app/billing/stripe_provider.py`;
the switches and secrets are in the *Billing* and *Secrets* sections of `.claude/skills/truebex-deploy/SKILL.md`.
The API runs on the owner's PC (scheduled task "Truebex API (port 8001)", data in `T:\truebex-api-data`, settings in
`X:\Truebex\server\.env`), not on the PF14 VM.

Stripe is on only when `STRIPE_SECRET_KEY` and `STRIPE_WEBHOOK_SECRET` are both set. With either one empty,
`/billing/plans` answers `provider: null` and checkout answers 503.

## Stripe accounts

| Stripe environment | Account | Used for |
|---|---|---|
| Sandbox "Truebex sandbox" | `acct_1UhVpBA6uzm6yGnf` | The sandbox API instance below. Test keys and test cards only. |
| Truebex, live mode | `acct_1UhXbGALZnP1sXLM` | `api.truebex.com`, once the owner says so. |
| Truebex, test mode | `acct_1UhXbGALZnP1sXLM` | Not used (Stripe advises sandboxes for new integrations). |

## Rules

- Keys and signing secrets go through TruePass only, by name. Nobody prints, pastes, logs or commits one, and no
  screenshot is taken while one is on screen. Every rule a key needs is named when it is captured, because only the
  owner can widen a captured key's rules later.
- Production (`server\.env`, `T:\truebex-api-data`) never holds a test key, and the sandbox never holds a live key
  or the production database. `scripts/stripe-sandbox.ps1` refuses both, and `sync_prices.py` refuses a key whose
  mode differs from `--env`.
- No live charge is made without the owner's word. Live checkout stays off until the first installer is on
  truebex.com/download/ (the owner, 2026-12-02), even with the Stripe account active.

## The sandbox instance

| | |
|---|---|
| Folder | `X:\truebex-api-sandbox` (outside every git repository): `.env`, `sandbox.db`, `storage\`, logs |
| Address | `http://127.0.0.1:8011`, started by hand, never by a scheduled task |
| Webhooks | A cloudflared quick tunnel (`https://<random>.trycloudflare.com`) while a test runs; it gets a new address each start |
| TruePass names | `truebex-sandbox-secret-key` (SECRET_KEY), `stripe-sandbox-secret-key`, `stripe-sandbox-webhook-secret` |

Set it up once:

1. `scripts\stripe-sandbox.ps1 -Action Init` makes the folder and the `.env` lines that hold no secret.
2. `truepass_generate truebex-sandbox-secret-key` (with `allowDeliver dotenv:X:/truebex-api-sandbox/.env:*`), then
   deliver it to `dotenv:X:/truebex-api-sandbox/.env:SECRET_KEY`.
3. Stripe shows a secret key only once, when it is made: an older key's Copy button is disabled. In the Stripe
   sandbox, Developers, API keys, Create secret key: "Building your own integration", "Full access, except sensitive
   operations" (no payouts or fund transfers), name `truebex-sandbox-api`, Create key. Press the dialog's Copy key
   button without looking at the page, then `truepass_capture stripe-sandbox-secret-key` with `expectPrefix rk_test_`
   (a key without the sensitive operations is a restricted key, `rk_`), `allowHttp api.stripe.com` and
   `allowDeliver dotenv:X:/truebex-api-sandbox/.env:*`. Deliver it to `...:STRIPE_SECRET_KEY`.
4. Sandbox settings Checkout needs: Settings, Public details: terms of service `https://truebex.com/terms/` and
   privacy policy `https://truebex.com/privacy/` (Checkout refuses `consent_collection` without a terms URL).
   Settings, Billing, Customer portal: save it once (the portal link fails until a configuration is saved).
   The sandbox's copied test address has a US postcode under GB, which Stripe refuses on save: use `SW1A 1AA`.
5. Prices: from the sandbox folder,
   `X:\Truebex\server\.venv\Scripts\python.exe X:\Truebex\server\scripts\sync_prices.py --provider stripe --env sandbox --dry-run`
   lists 15 prices as `created` (Pro and Team in GBP, USD and EUR, and the founding annual prices). Run it again
   without `--dry-run`. It fills `provider_prices` in `sandbox.db`.

Each test run:

1. `scripts\stripe-sandbox.ps1 -Action Start -Tunnel` prints the tunnel address.
2. Webhook destination in the sandbox (Workbench, Webhooks): `truebex-sandbox-api` (`we_1UiPUxA6uzm6yGnfuDq2LqZf`),
   `<tunnel>/billing/webhooks/stripe`, Your account, Snapshot, the account's API version, with the events
   `checkout.session.completed`, `checkout.session.expired`, `customer.subscription.created`, `.updated`,
   `.deleted`, `.paused`, `.resumed`, `invoice.paid`, `charge.refunded` and `charge.dispute.created` (the last two
   since 2026-12-03). The create page takes them in its address:
   `.../workbench/webhooks/create?events=<the ten, comma-separated>`. It was made on 2026-12-03 and its secret is in
   TruePass as `stripe-sandbox-webhook-secret` (`expectPrefix whsec_`, the same `allowDeliver`; after the eye icon,
   the copy icon is the one to its left, and the right-hand icon rolls the secret). **Each later run: only move
   the destination** to the new tunnel address; the signing secret stays. From the sandbox folder,
   `...\python.exe X:\Truebex\server\scripts\stripe_sandbox_scenarios.py point --webhook we_1UiPUxA6uzm6yGnfuDq2LqZf`
   does it through the API (it also sets the ten events). Between runs the destination
   fails, as nothing is listening; Stripe may email about it, which is harmless in the sandbox.
   After delivering a secret, `-Action Restart` restarts the API only, so the tunnel and its address stay.
   Stripe offers only the account's current API version for a destination (2026-11-18.endive on 2026-12-03), not the
   library's 2024-12-18.acacia. That is fine: the handler re-fetches subscriptions and reads an invoice's subscription
   from both the old and the new place (`_invoice_subscription`).
3. From the sandbox folder: `...\python.exe X:\Truebex\server\scripts\stripe_sandbox_checkout.py open` makes a test
   account (an example.com address) and prints a Checkout link. Pay on it with Stripe's test card 4242 4242 4242 4242,
   any future date, any CVC.
4. `...\python.exe X:\Truebex\server\scripts\stripe_sandbox_checkout.py check --db X:\truebex-api-sandbox\sandbox.db`
   shows the payment `paid`, the subscription `active` on the plan, the account's plan, and the Stripe events the
   webhook applied.
5. `scripts\stripe-sandbox.ps1 -Action Stop` stops the API and the tunnel.

Proven on 2026-12-03 (test account `stripe-sandbox+1796263978@example.com`, Pro monthly, GBP 24.00, test card 4242,
UK test address):

```
payment      tbx_c8f5aab520692cb042f98053  pro  2400 GBP  status paid  consent_version 2026-10-09
subscription pro month  status active  provider stripe  current_period_end 2027-01-03
account plan 'pro'
stripe events applied: 4
    invoice.paid ignored                  (only renewal invoices, billing_reason subscription_cycle, are recorded)
    checkout.session.completed applied
    customer.subscription.updated applied
    customer.subscription.created applied
```

`POST /billing/portal` answered 200 with a `billing.stripe.com` session. Renewals, failed payments, cancelling,
plan changes, refunds, chargebacks and the withdrawal were proven the same day (next section); Stripe Tax on
2026-12-04 ("Tax", below). Checkout's success page went to
`http://127.0.0.1:8011/dashboard/billing/?checkout=success` (404): the sandbox has no site, since `SITE_URL` is the
API itself.

### Every scenario (2026-12-03)

`stripe_sandbox_scenarios.py run` (from the sandbox folder, after `point`) makes a new test account and a Stripe
test clock per scenario, so months pass in minutes; Stripe bills, retries and cancels on the clock and its signed
webhooks reach the sandbox API through the tunnel; the customer's own steps go through the API's endpoints. Results
go to `scenario-results.json` there; `cleanup` deletes the clocks. The subscription is created through the API with
the metadata our checkout writes (Checkout itself is proven above and by the withdrawal below). All 13 passed:

| Scenario | What happened | Plan |
|---|---|---|
| Monthly renewal (x2) | invoice `subscription_cycle` paid, renewal recorded, period moved | Pro throughout |
| Card declined at renewal | Stripe `past_due`, ours `past_due`; the portal still opens to fix the card | **Free at once** (no grace) |
| Card fixed, invoice paid | `active` again, renewal recorded | Pro again |
| Retries run out (card keeps failing) | Stripe cancels after its retries (about 3 weeks), ours `canceled` | Free |
| Cancel in Billing (`/billing/cancel`) | `cancel_at_period_end`; a second cancel answers 409; no renewal invoice | Pro to the period end, then Free |
| Cancel, then resume (as in the portal) | the flag clears and it renews | Pro |
| Monthly -> annual -> Team -> +2 seats -> Pro | every change prorated and paid at once (`always_invoice`); the downgrade leaves a credit on the Stripe customer, not a card refund | follows each change |
| Annual renewal, cooling-off refund (`/billing/cancel` with `refund`) | cancelled now, refund made with the restricted `rk_test_` key | Free |
| EU withdrawal (`/billing/withdraw`, real Checkout, Berlin address, EUR 189 founding annual) | cancelled now, EUR 189 refunded | Free |
| Full refund in Stripe (the terms' new-annual refund) | `charge.refunded` cancels the subscription at once | Free |
| Partial refund in Stripe (goodwill) | nothing changes | Pro |
| Chargeback (test card `pm_card_createDispute`) | `charge.dispute.created` cancels the subscription at once | Free |
| Checkout left unpaid, session expired | our payment `canceled` | Free |
| Unsigned and forged webhooks | 400; nothing applied; no event applied twice | Free |

Notes from the run: the cooling-off refunded the whole year because the sandbox's real clock is before the test
clock's renewal date (in production the days used are kept). One webhook answered 500 while a test clock was still
moving (Stripe refuses changes then); Stripe sent it again and it applied. That cannot happen without test clocks.

### Refunds and chargebacks (for the owner)

- **Refund a customer** (the terms' refund of a new annual plan, asked by e-mail within 14 days): Stripe Dashboard,
  the payment, Refund, the full amount. A full refund of the subscription's latest payment ends the plan at once
  (the API cancels the subscription in Stripe). A **partial** refund, or a refund of an older month, only returns
  money: the plan carries on.
- **Customers' own exits** (cancel at the period end; the cooling-off after an annual renewal; the EU withdrawal)
  are in Billing on the website and need nothing from the owner.
- **A chargeback** ends the subscription at once, so the card is not charged again. Answer the dispute in the
  Stripe Dashboard (Payments, Disputes) with the order details; winning it does not restore the plan.
- **AI credit packs**: a full refund or a chargeback takes back what is left of the pack; credits already used stay
  used.

How plans are stored and protected, and what the security review left open: `docs/billing/paid-access.md`.

### Tax (2026-12-04)

The owner chose (docs/billing/vat.md): GBP and EUR prices include VAT, USD prices have tax added, Stripe Tax Basic.

- **Code.** `server/app/billing/tax.py` is the one rule. `sync_prices.py` sets `tax_behavior` on every Stripe price it
  creates, and once on a price made before the rule. Credit packs and invoice items carry it too. The site says the
  same: the pricing page, Billing and the credit packs name VAT as included in GBP and EUR, and tax as added to USD.
  So does the key information (`notices.KEY_INFO_TAX`).
- **Stripe Tax settings,** live and sandbox: head office 167-169 Great Portland Street, London W1W 5PF. Prices
  include tax by currency ("Automatic"). The preset tax code is `txcd_10103101` ("SaaS, electronic download,
  business use"). The business/personal split only matters for US sales.
- **Sandbox registrations** (test only): United Kingdom (standard) and Ireland (non-Union OSS).
  `STRIPE_TAX_ENABLED=true` is in the sandbox `.env`. The sandbox's 15 prices now carry their tax behaviour.
- **Proven** with invoice previews, Pro monthly:
  | Customer | Price | Tax | Total |
  |---|---|---|---|
  | London | GBP 24 | GBP 4 VAT, included (standard rated) | GBP 24 |
  | Berlin | EUR 27 | EUR 4.31 VAT (19%), included | EUR 27 |
  | Berlin, with a VAT number | EUR 27 | 0 (reverse charge) | EUR 27 |
  | New York | USD 29 | 0, added on top (`not_collecting`: no US registration) | USD 29 |
- **Live has no registrations yet.** They go in only once HMRC and Ireland's Revenue have given the numbers
  (vat.md, the owner's steps). Without them, live Checkout charges no tax at all.

## Going live: the checklist

Do this on the owner's word, after Stripe says the account is active and the first installer is on
truebex.com/download/. About 20 minutes. Steps 5 and 8 change production and need his yes each time.

1. **Check the account.** Stripe connector, live mode: `charges_enabled` and `payouts_enabled` are true and
   `requirements.currently_due` is empty. (On 2026-12-02 they already were.)
2. **Live settings in the Stripe Dashboard.** Settings, Public details: terms `https://truebex.com/terms/`, privacy
   `https://truebex.com/privacy/`, support email, and the one public support phone. Settings, Billing, Customer
   portal: allow cancelling, updating the payment method and seeing invoices, then save. (Both done 2026-12-03 with
   the owner's yes: support@truebex.com, cancellations at the end of the period, no plan switching.) Settings, Tax:
   head office, Automatic tax behaviour and the preset code are set (2026-12-04). **Before the first sale**, add the
   registrations under Tax, Registrations: United Kingdom with the VAT number from HMRC, and European Union,
   non-Union OSS in Ireland, with the OSS number from Revenue. Billing, Subscriptions and emails: "Send emails when
   card payments fail", with the Stripe-hosted page, is on (2026-12-04).
3. **Live secret key.** Developers, API keys, live mode, Create secret key, the same choices as the sandbox ("Building
   your own integration", "Full access, except sensitive operations", name `truebex-api-live`). Stripe shows it only
   once: press Copy key without looking at the page. Then `truepass_capture stripe-live-secret-key` with
   `expectPrefix rk_live_` (or `sk_live_` if a full-access key is chosen instead), `allowHttp api.stripe.com` and
   `allowDeliver dotenv:X:/Truebex/server/.env:STRIPE_SECRET_KEY`. Deliver it. (Such a key refunds: proven with the
   sandbox's `rk_test_` key on 2026-12-03.)
4. **Webhook.** Developers, Webhooks, live mode: endpoint `https://api.truebex.com/billing/webhooks/stripe` with the
   same ten events as the sandbox (`charge.refunded` and `charge.dispute.created` included). Copy its signing secret, `truepass_capture stripe-live-webhook-secret` with
   `expectPrefix whsec_` and `allowDeliver dotenv:X:/Truebex/server/.env:STRIPE_WEBHOOK_SECRET`. Deliver it.
5. **Back up the production database** (`T:\truebex-api-data\auth.db` to
   `X:\_git-backups\truebex-api-db\<stamp>-before-stripe-live`), then the prices, in `X:\Truebex\server`:
   `.venv\Scripts\python.exe scripts\sync_prices.py --provider stripe --env production --dry-run` must list the
   same 15 prices as `created`. If it does, run it without `--dry-run`. Set `STRIPE_TAX_ENABLED=true` in
   `server\.env` with the other Stripe values.
6. **Restart the API** (the owner's yes): `schtasks /End /TN "Truebex API (port 8001)"`, stop the python that still
   holds port 8001, `schtasks /Run /TN "Truebex API (port 8001)"` (a second `/Run` if nothing listens after a
   minute; uvicorn takes 30 to 40 seconds).
7. **Check.** `https://api.truebex.com/health/deep` answers 200. `https://api.truebex.com/billing/plans` answers
   `provider: "stripe"`. The pricing page's Buy button opens a live Stripe Checkout page: close it without paying.
   In the Stripe Dashboard the webhook endpoint shows no failed deliveries.
8. **First real payment** (optional, the owner's own card and his word): buy Pro monthly, see the subscription in
   the dashboard, then refund it in full in Stripe: the plan must go back to Free within a minute.
9. Update `X:\truebex-projects\projects.json` if a deploy step changed, run `node X:\truebex-projects\status.mjs
   --fetch`, commit and push `PROJECTS.md`.

To switch Stripe off again: empty `STRIPE_WEBHOOK_SECRET` in `server\.env` and restart the API.
`/billing/plans` then answers `provider: null` and checkout answers 503. Subscriptions already sold carry on in Stripe.
