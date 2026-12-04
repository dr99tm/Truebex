"""Whether a price includes tax (the owner, 2026-12-04, docs/billing/vat.md).

GBP and EUR prices include VAT, so a UK or EU person pays the advertised price;
USD prices have tax added, as US buyers expect. The Stripe provider sets this on
every price and invoice item it creates, so the account's default can never
change what a price means; the site says the same (src/lib/catalogue.ts
taxIncluded) and so does the key information (notices.KEY_INFO_TAX).
"""

TAX_ADDED = frozenset({"usd", "cad"})


def tax_behavior(currency: str) -> str:
    """Stripe's `tax_behavior` for a price in this currency."""
    return "exclusive" if currency.lower() in TAX_ADDED else "inclusive"
