"""The website's e-mail verification (2026-12-03): /verify-email/ and the
dashboard's notice. As /reset-password/: the token rides in the URL fragment,
the page wipes it, loads no analytics beacon, and is neither indexed nor in
the sitemap. The page checks read `out/` and skip without it."""

from pathlib import Path

import pytest

from .test_site_pf13 import BEACON, OUT, ROOT, page

SRC = ROOT / "src"


def _src(rel: str) -> str:
    return (SRC / rel).read_text(encoding="utf-8")


def test_verify_email_source_reads_the_fragment_only():
    form = _src("components/auth/VerifyEmailForm.tsx")
    assert "window.location.hash" in form and "replaceState" in form
    for leak in ("useSearchParams", "location.search", "searchParams", "console.", "localStorage", "sessionStorage"):
        assert leak not in form, leak
    page_src = _src("app/verify-email/page.tsx")
    assert "<Footer" not in page_src and "index: false" in page_src and "alternates" not in page_src
    assert "verify-email" not in _src("app/sitemap.ts")
    # The API mails the address the page reads; the dashboard offers a new link.
    assert "/verify-email/#token=" in (ROOT / "server" / "app" / "email_verify.py").read_text(encoding="utf-8")
    assert "sendVerificationEmail" in _src("app/dashboard/page.tsx")


@pytest.fixture(scope="module")
def built() -> Path:
    if not (OUT / "index.html").exists():
        pytest.skip("out/ not built (the verify gate builds it before pytest)")
    return OUT


def test_verify_email_page_private(built):
    doc = page("verify-email/index.html")
    robots = [e["attrs"].get("content", "") for e in doc.all("meta") if e["attrs"].get("name") == "robots"]
    assert robots and all("noindex" in c for c in robots), robots
    assert doc.canonical() is None
    html = (built / "verify-email" / "index.html").read_text(encoding="utf-8")
    assert BEACON not in html
