"""Which proxy headers are believed, for each hosting set-up.

Staging relays through Vercel (CLIENT_IP_HEADER=x-real-ip); production sits
behind Cloudflare (cf-connecting-ip). Each set-up must believe only its own
proxy's headers: the other proxy's headers can be typed in by anyone who
calls the server directly.
"""
from types import SimpleNamespace

import pytest

from app.core import net
from app.core.config import settings


def _request(headers: dict, host: str = "203.0.113.9"):
    return SimpleNamespace(headers={k.lower(): v for k, v in headers.items()},
                           client=SimpleNamespace(host=host))


@pytest.fixture
def proxy(monkeypatch):
    def use(header: str):
        monkeypatch.setattr(settings, "CLIENT_IP_HEADER", header)
    return use


def test_behind_cloudflare_the_cloudflare_address_and_place_are_used(proxy):
    proxy("cf-connecting-ip")
    req = _request({"cf-connecting-ip": "45.215.233.57", "cf-ipcountry": "ZM", "cf-ipcity": "Kitwe",
                    "x-real-ip": "198.51.100.1", "x-vercel-ip-country": "US", "x-vercel-ip-city": "Fake"})
    assert net.client_ip(req) == "45.215.233.57"
    place = net.approximate_location(req)
    assert "Kitwe" in place and "Fake" not in place


def test_behind_vercel_the_vercel_address_and_place_are_used(proxy):
    proxy("x-real-ip")
    req = _request({"x-real-ip": "45.215.233.57", "x-vercel-ip-country": "ZM", "x-vercel-ip-city": "Kitwe",
                    "cf-ipcountry": "DE", "cf-ipcity": "Frankfurt"})
    assert net.client_ip(req) == "45.215.233.57"
    place = net.approximate_location(req)
    assert "Kitwe" in place and "Frankfurt" not in place


def test_a_made_up_address_falls_back_to_the_connection(proxy):
    proxy("cf-connecting-ip")
    req = _request({"cf-connecting-ip": "not-an-address"}, host="203.0.113.9")
    assert net.client_ip(req) == "203.0.113.9"
