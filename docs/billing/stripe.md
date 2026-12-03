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
3. In the Stripe sandbox, under Developers, API keys, press Copy on the secret key (Stripe shows a secret key only
   when it is created: an older key's Copy button is disabled, so a new key is made with Create secret key, "Building
   your own integration", "Full access, except sensitive operations"), then `truepass_capture
   stripe-sandbox-secret-key` with `expectPrefix sk_test_`, `allowHttp api.stripe.com` and
   `allowDeliver dotenv:X:/truebex-api-sandbox/.env:*`. Deliver it to `...:STRIPE_SECRET_KEY`.
4. Sandbox settings Checkout needs: Settings, Public details: terms of service `https://truebex.com/terms/` and
   privacy policy `https://truebex.com/privacy/` (Checkout refuses `consent_collection` without a terms URL).
   Settings, Billing, Customer portal: save it once (the portal link fails until a configuration is saved).
5. Prices: from the sandbox folder,
   `X:\Truebex\server\.venv\Scripts\python.exe X:\Truebex\server\scripts\sync_prices.py --provider stripe --env sandbox --dry-run`
   lists 15 prices as `created` (Pro and Team in GBP, USD and EUR, and the founding annual prices). Run it again
   without `--dry-run`. It fills `provider_prices` in `sandbox.db`.

Each test run:

1. `scripts\stripe-sandbox.ps1 -Action Start -Tunnel` prints the tunnel address.
2. Webhook endpoint in the sandbox (Developers, Webhooks): `<tunnel>/billing/webhooks/stripe` with the events
   `checkout.session.completed`, `checkout.session.expired`, `customer.subscription.created`, `.updated`,
   `.deleted`, `.paused`, `.resumed` and `invoice.paid`. First time: create it, press Copy on its signing secret and
   `truepass_capture stripe-sandbox-webhook-secret` (`expectPrefix whsec_`, the same `allowDeliver`), deliver it to
   `...:STRIPE_WEBHOOK_SECRET`, then `-Action Stop` and `-Action Start -Tunnel` again. Later runs: only edit the
   endpoint's URL (the signing secret stays the same).
3. From the sandbox folder: `...\python.exe X:\Truebex\server\scripts\stripe_sandbox_checkout.py open` makes a test
   account (an example.com address) and prints a Checkout link. Pay on it with Stripe's test card 4242 4242 4242 4242,
   any future date, any CVC.
4. `...\python.exe X:\Truebex\server\scripts\stripe_sandbox_checkout.py check --db X:\truebex-api-sandbox\sandbox.db`
   shows the payment `paid`, the subscription `active` on the plan, the account's plan, and the Stripe events the
   webhook applied.
5. `scripts\stripe-sandbox.ps1 -Action Stop` stops the API and the tunnel.

## Going live: the checklist

Do this on the owner's word, after Stripe says the account is active and the first installer is on
truebex.com/download/. About 20 minutes. Steps 5 and 8 change production and need his yes each time.

1. **Check the account.** Stripe connector, live mode: `charges_enabled` and `payouts_enabled` are true and
   `requirements.currently_due` is empty. (On 2026-12-02 they already were.)
2. **Live settings in the Stripe Dashboard.** Settings, Public details: terms `https://truebex.com/terms/`, privacy
   `https://truebex.com/privacy/`, support email, and the one public support phone. Settings, Billing, Customer
   portal: allow cancelling, updating the payment method and seeing invoices, then save. (Both done 2026-12-03 with
   the owner's yes: support@truebex.com, cancellations at the end of the period, no plan switching.) Settings, Tax: as
   the owner decides on `docs/billing/vat.md` (`STRIPE_TAX_ENABLED` stays `false` until then).
3. **Live secret key.** Developers, API keys, live mode: the owner presses Copy on the secret key (Stripe shows a new
   live key only once). Then `truepass_capture stripe-live-secret-key` with `expectPrefix sk_live_`,
   `allowHttp api.stripe.com` and `allowDeliver dotenv:X:/Truebex/server/.env:STRIPE_SECRET_KEY`. Deliver it.
4. **Webhook.** Developers, Webhooks, live mode: endpoint `https://api.truebex.com/billing/webhooks/stripe` with the
   same eight events as the sandbox. Copy its signing secret, `truepass_capture stripe-live-webhook-secret` with
   `expectPrefix whsec_` and `allowDeliver dotenv:X:/Truebex/server/.env:STRIPE_WEBHOOK_SECRET`. Deliver it.
5. **Back up the production database** (`T:\truebex-api-data\auth.db` to
   `X:\_git-backups\truebex-api-db\<stamp>-before-stripe-live`), then the prices, in `X:\Truebex\server`:
   `.venv\Scripts\python.exe scripts\sync_prices.py --provider stripe --env production --dry-run` must list the
   same 15 prices as `created`. If it does, run it without `--dry-run`.
6. **Restart the API** (the owner's yes): `schtasks /End /TN "Truebex API (port 8001)"`, stop the python that still
   holds port 8001, `schtasks /Run /TN "Truebex API (port 8001)"` (a second `/Run` if nothing listens after a
   minute; uvicorn takes 30 to 40 seconds).
7. **Check.** `https://api.truebex.com/health/deep` answers 200. `https://api.truebex.com/billing/plans` answers
   `provider: "stripe"`. The pricing page's Buy button opens a live Stripe Checkout page: close it without paying.
   In the Stripe Dashboard the webhook endpoint shows no failed deliveries.
8. **First real payment** (optional, the owner's own card and his word): buy Pro monthly, see the subscription in
   the dashboard, then refund it in Stripe.
9. Update `X:\truebex-projects\projects.json` if a deploy step changed, run `node X:\truebex-projects\status.mjs
   --fetch`, commit and push `PROJECTS.md`.

To switch Stripe off again: empty `STRIPE_WEBHOOK_SECRET` in `server\.env` and restart the API.
`/billing/plans` then answers `provider: null` and checkout answers 503. Subscriptions already sold carry on in Stripe.
