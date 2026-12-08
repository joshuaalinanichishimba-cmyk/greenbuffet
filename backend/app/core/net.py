"""Who is on the other end of a request: their network address, and roughly
where it is.

On the counter computer the browser connects straight to the server, so the
connection's own address is the answer. A hosted server sits behind a proxy,
which passes the visitor's address in a header. Only a header the proxy
itself sets can be trusted: anything else the visitor can type in. On Render
that is the Cloudflare header CF-Connecting-IP, which Cloudflare always
overwrites; X-Forwarded-For is appended to, not replaced, so its first entry
is whatever the visitor sent. CLIENT_IP_HEADER names the trusted header; with
none set, the connection's address is used.
"""
from __future__ import annotations

import ipaddress

from app.core.config import settings

# Two-letter country codes for the places the restaurant's staff are likely
# to sign in from; any other country is shown by its code.
COUNTRIES = {
    "ZM": "Zambia", "ZA": "South Africa", "ZW": "Zimbabwe", "MW": "Malawi", "TZ": "Tanzania",
    "CD": "DR Congo", "BW": "Botswana", "NA": "Namibia", "MZ": "Mozambique", "AO": "Angola",
    "KE": "Kenya", "GB": "United Kingdom", "US": "United States", "IN": "India", "CN": "China",
    "AE": "United Arab Emirates", "NG": "Nigeria", "DE": "Germany", "FR": "France", "NL": "Netherlands",
}


def _connection(request) -> str:
    client = getattr(request, "client", None)
    return client.host if client else ""


def client_ip(request) -> str:
    """The visitor's address, from the trusted proxy header when one is set."""
    header = settings.CLIENT_IP_HEADER.strip().lower()
    if header:
        value = (request.headers.get(header) or "").split(",")[0].strip()
        try:
            return str(ipaddress.ip_address(value))
        except ValueError:
            pass
    return _connection(request)


def is_loopback(request) -> bool:
    """The server computer itself. Judged on the connection, and never when a
    proxy is in front (then every connection comes from the proxy)."""
    if settings.CLIENT_IP_HEADER.strip():
        return False
    return _connection(request) in ("127.0.0.1", "::1", "localhost")


def approximate_location(request) -> str:
    """Roughly where the address is, from what the trusted proxy says, without
    sending the address anywhere. Empty when nothing is known."""
    ip = client_ip(request)
    try:
        addr = ipaddress.ip_address(ip)
        if addr.is_loopback:
            return "the server computer itself"
        if addr.is_private:
            return "the restaurant's own network"
    except ValueError:
        pass
    if not settings.CLIENT_IP_HEADER.strip():
        return ""  # no trusted proxy: any location header could be made up
    # Only the headers of the proxy that is trusted for the address. Behind
    # Vercel's relay (x-real-ip) the Cloudflare headers describe Vercel's own
    # server; behind Cloudflare (cf-connecting-ip) anyone could type Vercel's.
    if settings.CLIENT_IP_HEADER.strip().lower() == "x-real-ip":
        city_h, code_h = "x-vercel-ip-city", "x-vercel-ip-country"
    else:
        city_h, code_h = "cf-ipcity", "cf-ipcountry"
    city = (request.headers.get(city_h) or "").strip()
    code = (request.headers.get(code_h) or "").strip().upper()
    if code in ("", "XX", "T1"):
        code = ""
    country = COUNTRIES.get(code, code)
    return ", ".join(x for x in (city, country) if x)
