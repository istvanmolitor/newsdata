"""URL-ek kezelése, HTML letöltése és mentése a fájlrendszerre."""

import hashlib
import re
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from .config import HTML_DIR, TIMEOUT, USER_AGENT

# A JSON-LD scripteket (strukturált adat, nem futtatható kód) megtartjuk, a parserek használják
SCRIPT_RE = re.compile(
    r"<script\b(?![^>]*application/ld\+json)[^>]*>.*?</script\s*>|<script\b[^>]*/>", re.IGNORECASE | re.DOTALL
)


def domain_host(url: str) -> str:
    """Az URL domainje kisbetűvel, port és "www." nélkül, pl. https://www.Index.hu:443/x -> index.hu"""
    host = urlparse(url).hostname
    if not host:
        raise ValueError(f"Érvénytelen URL, nincs benne domain: {url}")
    return host.removeprefix("www.")


def normalize_host(domain: str) -> str:
    """Elfogad "index.hu", "www.Index.hu" vagy teljes URL formát is, és a domains.host alakjára hozza."""
    domain = domain.strip()
    if "://" not in domain:
        domain = f"http://{domain}"
    host = domain_host(domain)
    if "." not in host:
        raise ValueError(f"Érvénytelen domain: {host}")
    return host


def validate_url(url: str) -> str:
    url = url.strip()
    if urlparse(url).scheme not in ("http", "https"):
        raise ValueError(f"Csak http(s) URL adható meg: {url}")
    domain_host(url)
    return url


def slugify(host: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", host.lower()).strip("-")


def html_path(url: str, domain_slug: str) -> Path:
    """data/html/<domain slug>/ab/cd/abcd....html, ahol abcd... az URL SHA-1 hashe"""
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()
    return HTML_DIR / domain_slug / digest[:2] / digest[2:4] / f"{digest}.html"


def fetch_html(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(charset, errors="replace")


def strip_scripts(html: str) -> str:
    return SCRIPT_RE.sub("", html)


def save_html(url: str, domain_slug: str) -> Path:
    """Letölti az URL-en lévő HTML-t, kiveszi belőle a scripteket, és lementi.

    Visszaadja a mentett fájl útvonalát. Hiba esetén kivételt dob.
    """
    html = fetch_html(url)
    target = html_path(url, domain_slug)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(strip_scripts(html), encoding="utf-8")
    return target
