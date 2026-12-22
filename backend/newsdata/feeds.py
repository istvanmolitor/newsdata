"""RSS / Atom csatornák letöltése és feldolgozása."""

import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from urllib.parse import urljoin

from .config import TIMEOUT, USER_AGENT

MAX_FEED_BYTES = 10 * 1024 * 1024


@dataclass
class ParsedFeed:
    title: str | None
    links: list[str] = field(default_factory=list)


def local_name(tag: str) -> str:
    """{http://www.w3.org/2005/Atom}entry -> entry"""
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def item_link(item: ET.Element, base_url: str) -> str | None:
    """Egy <item> (RSS 1.0/2.0) vagy <entry> (Atom) elem linkje."""
    orig = guid = link = None
    for child in item:
        name = local_name(child.tag)
        text = (child.text or "").strip()
        if name == "origLink" and text:  # FeedBurner: az eredeti cikk linkje
            orig = text
        elif name == "link":
            href = child.get("href")
            if href:  # Atom: <link rel="alternate" href="..."/>
                if child.get("rel", "alternate") == "alternate" and not link:
                    link = href.strip()
            elif text and not link:  # RSS: <link>...</link>
                link = text
        elif name == "guid" and text and child.get("isPermaLink", "true") == "true":
            guid = text
    found = orig or link or (guid if guid and guid.startswith(("http://", "https://")) else None)
    return urljoin(base_url, found) if found else None


def parse_feed(data: bytes, base_url: str = "") -> ParsedFeed:
    """RSS 0.9x/1.0/2.0 vagy Atom XML-ből kiszedi a csatorna címét és az elemek linkjeit (sorrendben, ismétlés nélkül)."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError(f"Nem értelmezhető XML: {exc}") from exc

    if local_name(root.tag) not in ("rss", "RDF", "feed"):
        raise ValueError(f"Nem RSS/Atom csatorna (gyökérelem: <{local_name(root.tag)}>)")

    # A cím a <channel> (RSS) vagy a <feed> (Atom) közvetlen <title> gyereke
    title = None
    for container in [root, *root]:
        if local_name(container.tag) in ("channel", "feed"):
            for child in container:
                if local_name(child.tag) == "title" and (child.text or "").strip():
                    title = child.text.strip()
                    break
        if title:
            break

    links: list[str] = []
    seen: set[str] = set()
    for el in root.iter():
        if local_name(el.tag) in ("item", "entry"):
            link = item_link(el, base_url)
            if link and link not in seen:
                seen.add(link)
                links.append(link)
    return ParsedFeed(title=title, links=links)


def fetch_feed(url: str) -> ParsedFeed:
    """Letölti és feldolgozza a csatornát. Hiba esetén kivételt dob."""
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, text/xml;q=0.9, */*;q=0.5",
        },
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        data = response.read(MAX_FEED_BYTES + 1)
        final_url = response.geturl()
    if len(data) > MAX_FEED_BYTES:
        raise ValueError(f"A csatorna túl nagy (> {MAX_FEED_BYTES // 1024 // 1024} MB)")
    return parse_feed(data, final_url)
