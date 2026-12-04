# VAT and Stripe Tax: the decision note

For the owner, to decide before live checkout opens. Researched 2026-12-03 from official pages: GOV.UK and the HMRC
manuals, the European Commission's OSS pages, Ireland's Revenue, and Stripe's docs and pricing. The source is linked after
each fact. These are readings of the published guidance, not a ruling. Where a point is a judgement it says so.

## Decided (the owner, 2026-12-04): the advice below, all of it

- Register for UK VAT (as a non-established business) and the EU non-Union OSS (Ireland) **before the first sale**.
- GBP and EUR prices include VAT; USD prices have tax added.
- Stripe Tax Basic. He files both returns himself every quarter.

Done the same day (`docs/billing/stripe.md`, "Tax"):
- **Code:** prices, credit packs and invoice items say whether tax is included (`server/app/billing/tax.py`).
- **Site copy:** follows the currency, so the contradiction in point 2 below is gone.
- **Stripe Tax settings,** live and sandbox: head office, tax behaviour by currency, the preset tax code.
- **Sandbox:** test UK and Ireland OSS registrations, with a London, a Berlin, a Berlin-business and a New York
  preview all correct.

**Left to the owner** (his own sign-ins; nobody else enters his government credentials):
1. UK VAT registration (step 2 below). HMRC sends the VAT number.
2. EU non-Union OSS registration with Ireland's Revenue (step 3 below). Revenue sends the OSS number.
3. With both numbers: add the two registrations in live Stripe, under Tax, Registrations (step 4). Then
   `STRIPE_TAX_ENABLED=true` goes in with launch day's other Stripe values (step 5).
4. Every quarter: both returns (step 6).

Live Checkout charges no tax until the registrations are in. It stays off until an installer is on /download/
anyway.

## The facts that decide it

TRUEBEX LTD is incorporated in England and Wales, with its registered office at a London address. The director runs
the business from Iraq, and the company has no UK staff or premises. It sells downloadable software as monthly and
annual subscriptions, in GBP, USD and EUR, to people and businesses anywhere.

### 1. EU consumers: VAT from the first sale

- Software downloads and software subscriptions are "electronically supplied services". The rules list "software and
  changes to or upgrades of software". Source: Regulation 282/2011 art. 7(2)(a) and Annex I,
  <https://publications.europa.eu/resource/cellar/5bc93f0b-2a93-11f0-8a44-01aa75ed71a1.0006.02/DOC_1>
- The EUR 10,000 threshold applies only to a seller established in one EU country, so a UK company can't use it. EU
  VAT is due on the **first** sale to an EU consumer, at the rate of the customer's country. Source: the Commission's
  OSS guide, section 9,
  <https://vat-one-stop-shop.ec.europa.eu/document/download/55f4ec9d-83e6-4942-9e8d-11d44c243087_en?filename=OSS+Guidelines_revised_1Jan2027_0.pdf>
- **How to pay it: the non-Union OSS scheme.** You register in one EU country of your choice, and one quarterly return
  in EUR covers every EU country. No EU representative or intermediary is needed.
  <https://vat-one-stop-shop.ec.europa.eu/one-stop-shop/register-oss_en>, <https://docs.stripe.com/tax/supported-countries/european-union>
  - Registration takes effect on the first day of the next quarter. If you sell earlier, it applies from the first
    sale, provided you tell the country by the 10th of the following month.
  - Each return and its payment are due by the end of the month after the quarter: 30 April, 31 July, 31 October and
    31 January. These dates don't move for weekends. A quarter with no EU sales still needs a nil return. Three late
    quarters in a row can get you put out of the scheme.
    <https://vat-one-stop-shop.ec.europa.eu/one-stop-shop/declare-and-pay-oss_en>
  - Sales in GBP or USD are converted at the European Central Bank rate on the last day of the quarter (OSS guide, Q15).
  - Records must be kept for 10 years.
    <https://vat-one-stop-shop.ec.europa.eu/one-stop-shop/record-keeping-and-audits-oss_en>
- **Proof of where the customer is.** Two items of evidence that agree, such as the billing address, the card's
  country or the IP address. The lighter one-item rule up to EUR 100,000 is written for EU-established sellers, so it
  probably doesn't cover us. Stripe Checkout already collects the billing country and the card.
  Source: Regulation 282/2011 art. 24b, 24d, 24f (link above).

### 2. EU and UK businesses: reverse charge

When a business customer gives a valid VAT number, no VAT is charged: the invoice says "reverse charge" and the
customer accounts for the VAT. These sales don't go on the OSS return. Checkout already asks for a VAT number
(`tax_id_collection` in `server/app/billing/stripe_provider.py`), and Stripe Tax applies the reverse charge on its
own. <https://docs.stripe.com/tax/supported-countries/european-union>

### 3. UK consumers: probably VAT from the first sale too

- The usual UK registration threshold is **GBP 90,000** a year, since 1 April 2024.
  <https://www.gov.uk/vat-registration/when-to-register>
- That threshold **does not apply to a non-established taxable person (NETP)**. A NETP must register as soon as it
  makes, or expects within 30 days, any taxable UK sale. Source: VAT Notice 700/1, sections 9.1 to 9.3,
  <https://www.gov.uk/government/publications/vat-notice-7001-should-i-be-registered-for-vat/vat-notice-7001-should-i-be-registered-for-vat>
- HMRC says a business is established where "essential management decisions are made and the business's central
  administration is carried out". It adds that UK incorporation "would not alone constitute a UK establishment", and
  that "a registered, serviced or virtual office address ... will not create a UK establishment".
  <https://www.gov.uk/hmrc-internal-manuals/vat-registration-manual/vatreg37150>. Notice 741A, paragraph 3.3, says the
  same: <https://www.gov.uk/guidance/vat-place-of-supply-of-services-notice-741a>
- **Judgement:** the company is managed from Iraq and has only a registered office in the UK. That makes it most
  likely a NETP, so it must register for UK VAT **before its first sale to a UK consumer**. UK business customers
  with a VAT number are reverse-charged and don't count towards this.
  <https://www.gov.uk/hmrc-internal-manuals/vat-registration-manual/vatreg37200>
- Being registered also lets the company reclaim UK VAT on its costs, including some costs from before it
  registered: goods up to 4 years back and services up to 6 months (Notice 700/1, sections 3.9 and 5.2).

### 4. Other countries

| Country | Registration needed for foreign sellers to consumers |
|---|---|
| Norway | Above NOK 50,000 in 12 months (VOEC scheme): <https://www.skatteetaten.no/en/business-and-organisation/vat-and-duties/vat/foreign/e-commerce-voec/> |
| Switzerland | Above CHF 100,000 of **worldwide** turnover, with a Swiss tax representative. It isn't settled whether that exemption covers electronic services to consumers: <https://www.estv.admin.ch/en/vat-liability-foreign-companies> |
| Australia | Above AUD 75,000 (simplified GST registration): <https://www.ato.gov.au/businesses-and-organisations/gst-excise-and-indirect-taxes/gst/registering-for-gst> |
| Canada | Above CAD 30,000 in 12 months (simplified GST/HST): <https://www.canada.ca/en/revenue-agency/services/tax/businesses/topics/gst-hst-businesses/digital-economy-gsthst/find-out-need-register/cross-border-threshold-amounts.html> |

None of these applies at launch. Stripe Tax watches the thresholds and emails at 90% and again when one is crossed.
<https://docs.stripe.com/tax/monitoring>. Japan, Singapore, India, Saudi Arabia, the UAE, South Africa and US states
were not checked; Stripe Tax monitoring covers most of them.

### 5. Stripe Tax: what it does and what it costs

- **What it does:**
  - It works out the right tax for each customer in Checkout, subscriptions and invoices.
  - It applies the reverse charge for valid VAT numbers.
  - It keeps the location evidence on each customer and produces the figures for each return.
  - It does **not** watch the home country, so with the head office set to the UK it never flags UK duties. That
    makes section 3 matter.
  - Deciding whether to register is left to you.
  - Source: <https://docs.stripe.com/tax/monitoring>
- **Tax Basic:** 0.5% of each transaction in places where you are registered (Checkout, Billing). It includes no
  filing. <https://stripe.com/gb/tax/pricing>
- **Tax Complete:** from GBP 70 a month on a 1-year contract (2 registrations, 200 transactions a month and 4 filings a
  year). Stripe then files the **Irish non-Union OSS** return for you. You still pay Revenue yourself, and filing
  outside the US may cost extra. <https://docs.stripe.com/tax/file-with-stripe-outside-us>, <https://stripe.com/gb/tax/pricing>
- **Prices including or excluding tax.**
  - EU consumers must be shown the full price including taxes:
    <https://europa.eu/youreurope/citizens/consumers/shopping/pricing-payments/index_en.htm>
  - Stripe's "Automatic" default treats USD and CAD prices as tax-exclusive and every other currency as tax-inclusive.
    A price's setting can't be changed once made.
    <https://docs.stripe.com/tax/products-prices-tax-codes-tax-behavior>
  - `sync_prices.py` creates prices without a `tax_behavior`, so they follow the account's default.

## What I advise

1. **Register in both places before the first sale:** UK VAT as a non-established business, and the EU non-Union OSS
   in Ireland. Both are free. Ireland works in English, and Stripe can file its return later if you want. Without
   these, every early sale to a UK or EU person leaves tax owed with no way to collect it.
2. **Prices:** GBP and EUR prices include VAT, and USD prices have tax added (Stripe's default). The advertised
   price is then what a UK or EU person pays, and the VAT comes out of it. On a GBP price the UK VAT is 1/6.
   **The site copy disagrees with itself today:** the pricing text says "Tax for your country is added at
   checkout" (`src/lib/constants.ts` lines 471 and 2631), while the Checkout consent line says "incl. VAT" (line 547).
   Once you choose, the copy changes to match. That is a site change for your yes.
3. **Stripe Tax Basic** (0.5% of each sale) at launch, with `STRIPE_TAX_ENABLED=true`. Move to Tax Complete
   (GBP 70 a month) only if filing the OSS return yourself becomes a burden. With few sales it is a short form.
4. File the returns yourself each quarter from Stripe Tax's reports, using the steps below.

## The steps, in order, done by you

1. **Choose** including or excluding VAT (advice: point 2 above). I then make the site copy and the Stripe setting
   match.
2. **UK VAT registration** at <https://www.gov.uk/register-for-vat>, as a business not established in the UK. The
   form uses form VAT1 if the online service sends you there. Have ready: the company number 17548249, its
   Corporation Tax UTR, the business bank account, a description ("sale of downloadable software subscriptions") and
   expected sales. HMRC sends the VAT number. Returns then go quarterly through Making Tax Digital software (HMRC
   lists free and paid ones), each due 1 month and 7 days after the quarter ends: <https://www.gov.uk/vat-returns>.
   Keep UK records for 6 years: <https://www.gov.uk/vat-record-keeping>.
3. **EU non-Union OSS registration** with Ireland's Revenue, through the VAT OSS service on ROS:
   <https://www.revenue.ie/en/vat/vat-ecommerce/non-union-scheme/index.aspx>. It asks for the company's name,
   address, contact details and a statement that it has no EU establishment. Revenue sends the OSS number and the
   ROS certificate. Do this before the first EU sale, or within 10 days after the month of it.
4. **Stripe, live mode, Settings, Tax:** head office = the London address. Default tax behaviour = Automatic, or
   your choice from step 1. Product tax code = the software subscription code Stripe suggests. Registrations =
   United Kingdom (the VAT number) and European Union, non-Union OSS (Ireland).
5. **Switch it on** as part of launch day (`docs/billing/stripe.md`, the going-live checklist): set
   `STRIPE_TAX_ENABLED=true` in `server/.env` with the other Stripe values, then restart the API. In the sandbox,
   one test purchase with a GB address and one with an EU address must show the right VAT before launch.
6. **Every quarter:**
   - From Stripe, Tax, Reports, take the UK figures for the HMRC return and the EU figures by country for the OSS
     return.
   - File both on time. Pay HMRC in GBP and Revenue in EUR.
   - File a nil OSS return in quarters without EU sales.
7. **Every few months,** look at Stripe Tax's threshold emails (Norway, Canada, Australia, Switzerland...) and
   register there when one is crossed.

## Open points this note does not settle

- **Corporate tax residence.** A company managed from Iraq may be tax resident where it is managed. That is
  corporation tax, not VAT, and needs its own look.
- **Iraq's own rules.** No official Iraqi page on foreign digital sellers turned up. Secondary sources mention
  E-Commerce Regulation No. 4 of 2025, with its tax instructions still to come.
- **The NETP point is a judgement.** If the owner wants certainty, HMRC's VAT helpline can confirm it before he
  registers: <https://www.gov.uk/government/organisations/hm-revenue-customs/contact/vat-enquiries>
