"""Which network address the server records, and where it says it is.
In-process: the proxy headers are typed in, as a visitor could.

    python -m pytest tests/test_client_address.py
"""
from types import SimpleNamespace

from app.core import net
from app.core.config import settings


def _req(host="41.60.200.9", **headers):
    return SimpleNamespace(client=SimpleNamespace(host=host), headers={k.replace("_", "-"): v for k, v in headers.items()})


def test_without_a_trusted_proxy_typed_in_headers_are_ignored(monkeypatch):
    monkeypatch.setattr(settings, "CLIENT_IP_HEADER", "")
    r = _req(x_forwarded_for="127.0.0.1", cf_connecting_ip="127.0.0.1", cf_ipcountry="ZM")
    assert net.client_ip(r) == "41.60.200.9"
    assert not net.is_loopback(r)
    assert net.approximate_location(r) == ""
    assert net.is_loopback(_req("127.0.0.1"))
    assert net.approximate_location(_req("192.168.1.20")) == "the restaurant's own network"


def test_behind_a_proxy_only_its_own_header_counts(monkeypatch):
    monkeypatch.setattr(settings, "CLIENT_IP_HEADER", "cf-connecting-ip")
    # The visitor's own X-Forwarded-For claim is not used, nor is loopback granted.
    r = _req("10.0.0.5", x_forwarded_for="127.0.0.1", cf_connecting_ip="41.72.100.7", cf_ipcountry="ZM")
    assert net.client_ip(r) == "41.72.100.7"
    assert not net.is_loopback(_req("127.0.0.1", cf_connecting_ip="127.0.0.1"))
    assert net.approximate_location(r) == "Zambia"
    # Rubbish in the header falls back to the connection, never to the rubbish.
    assert net.client_ip(_req("10.0.0.5", cf_connecting_ip="not-an-address")) == "10.0.0.5"
    assert net.approximate_location(_req("10.0.0.5", cf_connecting_ip="8.8.8.8", cf_ipcountry="XX")) == ""
