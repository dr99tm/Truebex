"""scripts/stripe_sandbox_checkout.py drives only an API on this machine."""

import pytest

from scripts import stripe_sandbox_checkout as sandbox


@pytest.mark.parametrize("api", ["https://api.truebex.com", "http://192.168.1.5:8011", "https://x.trycloudflare.com"])
def test_refuses_an_api_off_this_machine(api):
    with pytest.raises(SystemExit, match="not on this machine"):
        sandbox._client(api)


@pytest.mark.parametrize("api", ["http://127.0.0.1:8011", "http://localhost:8011/"])
def test_takes_the_local_sandbox(api):
    with sandbox._client(api, "token") as client:
        assert client.headers["Authorization"] == "Bearer token"
