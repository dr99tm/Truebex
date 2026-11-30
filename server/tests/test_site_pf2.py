"""PF2 build checks: read the static export in out/ (the verify gate builds it
before pytest runs). Skipped when out/ is absent."""

import re
from functools import cache
from pathlib import Path

import pytest

OUT = Path(__file__).resolve().parents[2] / "out"

pytestmark = pytest.mark.skipif(
    not (OUT / "index.html").exists(), reason="needs the static build in out/ (npm run build)"
)

PADDLE_JS = "cdn.paddle.com"


@cache
def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="ignore")


def _pages() -> list[Path]:
    return sorted(OUT.rglob("*.html"))


def _loads(page: Path, needle: str) -> bool:
    """The page names `needle` itself or through a script chunk it loads."""
    html = _text(page)
    if needle in html:
        return True
    for src in set(re.findall(r"/_next/static/[\w./-]+\.js", html)):
        chunk = OUT / src.lstrip("/")
        if chunk.exists() and needle in _text(chunk):
            return True
    return False


def test_site_pf2_checkout_noindex():
    page = OUT / "checkout" / "index.html"
    assert page.exists()
    html = _text(page)
    assert re.search(r'<meta name="robots" content="noindex, nofollow"', html)
    assert html.count("<h1") == 1
    assert _loads(page, PADDLE_JS)
    others = [p.relative_to(OUT).as_posix() for p in _pages() if p != page and _loads(p, PADDLE_JS)]
    assert others == []


def test_site_pf2_no_wayl_in_public_pages():
    files = _pages() + sorted(OUT.rglob("*.txt"))
    hits = [
        (f.relative_to(OUT).as_posix(), word)
        for f in files
        for word in ("Wayl", "QiCard", "IQD")
        if word in _text(f)
    ]
    assert hits == []


COMPANY_NUMBER = "17548249"
REGISTERED_OFFICE = "167-169 Great Portland Street, 5th Floor, London W1W 5PF"


def test_site_pf2_terms_and_privacy_name_the_seller():
    # The owner, 2026-12-01: Stripe processes the cards and Truebex Ltd is the
    # seller (no Paddle reseller), so both pages name the company.
    terms = _text(OUT / "terms" / "index.html")
    assert "Paid plans are sold by Truebex Ltd" in terms and "Stripe" in terms
    assert COMPANY_NUMBER in terms and REGISTERED_OFFICE in terms
    assert "14 days" in terms
    assert "Paddle" not in terms and "Merchant of Record" not in terms
    # The refund policy (the owner, 2026-12-01).
    assert "<strong>Refunds" in terms and "we refund it in full" in terms
    assert "we refund the rest of the year" in terms and "Monthly plans are not refunded" in terms
    privacy = _text(OUT / "privacy" / "index.html")
    assert "Stripe" in privacy and "postcode" in privacy
    assert COMPANY_NUMBER in privacy and "controller" in privacy
    assert "Paddle" not in privacy


@pytest.mark.parametrize("page", ["index.html", "ar/index.html", "pricing/index.html", "terms/index.html"])
def test_site_pf2_footer_names_the_company(page):
    # UK trading disclosures: registered name, number, place and office on the site.
    html = _text(OUT / page)
    assert "TRUEBEX LTD" in html and COMPANY_NUMBER in html
    assert "England and Wales" in html and REGISTERED_OFFICE in html


def test_site_pf2_billing_page_noindex():
    html = _text(OUT / "dashboard" / "billing" / "index.html")
    assert re.search(r'<meta name="robots" content="noindex, nofollow"', html)


# --- PF2b: GD5 7.4 draft wording stays out of the site until approved --------------------


def _draft_fragments() -> list[str]:
    """The fixed runs of every GD5 7.4 draft a page could show (the parts
    between `{slots}`), at least 16 characters long."""
    from app.billing import notices

    runs = []
    for wording in notices.SITE_DRAFTS:
        for run in re.split(r"\{\w+\}", wording.text):
            run = run.strip(" .,()")
            if len(run) >= 16:
                runs.append(run)
    return runs


def _plain(text: str) -> str:
    """Page or script text with HTML entities and JS string escapes undone."""
    import html

    return html.unescape(text).replace("\\'", "'").replace('\\"', '"').replace("\\u2014", "—")


def test_site_pf2b_no_draft_wording_in_out():
    import os

    from app.config import get_settings

    if os.environ.get("NEXT_PUBLIC_LEGAL_WORDING_APPROVED") == "true" or get_settings().legal_wording_approved:
        pytest.skip("built with the approved wording")
    fragments = _draft_fragments()
    assert "Withdraw from contract" in fragments and "Confirm withdrawal" in fragments
    assert any(f.startswith("I'm buying for a business") for f in fragments)
    files = _pages() + sorted(OUT.rglob("*.txt")) + sorted((OUT / "_next").rglob("*.js"))
    hits = [
        (f.relative_to(OUT).as_posix(), frag)
        for f in files
        for frag in fragments
        if frag in _plain(_text(f))
    ]
    assert hits == []


# --- PF2c: one-off items named in the payment history -------------------------------------


def test_site_pf2c_billing_history_names_credit_packs():
    """The Billing page names an AI credit pack in its payment history
    ("5,000 AI credits · One-off"), never by its plan id `ai_credits`."""
    page = OUT / "dashboard" / "billing" / "index.html"
    assert _loads(page, "{credits} AI credits") and _loads(page, "One-off")
    source = (OUT.parent / "src" / "app" / "dashboard" / "billing" / "page.tsx").read_text(encoding="utf-8")
    assert "BILLING.history.items" in source and "cat.tiers.find((t) => t.id === p.plan)?.name ?? p.plan" not in source
