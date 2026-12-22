"""Személyek Wikipédia-szócikkének megkeresése (MediaWiki API) és a szócikk képe.

A keresés pontos címegyezéssel történik (az átirányításokat követve): a személy neve a szócikk címe.
Az egyértelműsítő lapok kimaradnak, és a Wikidata alapján csak ember (P31 = Q5) szócikke fogadható el.
"""

import json
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .config import TIMEOUT, WIKI_LANG, WIKI_USER_AGENT

HUMAN_QID = "Q5"


class WikiError(Exception):
    """A Wikipédia / Wikidata API nem érhető el, vagy hibát adott."""


@dataclass
class WikiPage:
    title: str
    url: str  # a szócikk kanonikus URL-je
    wikidata_id: str | None
    disambiguation: bool
    image_url: str | None  # a szócikk fő képe (legfeljebb WIKI_IMAGE_SIZE pixel széles bélyegkép)


WIKI_IMAGE_SIZE = 1000


def _get_json(url: str, params: dict) -> dict:
    request = urllib.request.Request(
        f"{url}?{urllib.parse.urlencode(params)}", headers={"User-Agent": WIKI_USER_AGENT}
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT * 3) as response:
            data = json.load(response)
    except Exception as exc:
        raise WikiError(f"A Wikipédia API nem érhető el: {exc}") from exc
    if "error" in data:
        raise WikiError(f"Wikipédia API hiba: {data['error'].get('info') or data['error']}")
    return data


def clean_image_url(url: str) -> str:
    """Az API által hozzáfűzött utm_* paraméterek nélkül."""
    parts = urllib.parse.urlsplit(url)
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query) if not k.startswith("utm_")]
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


def find_page(title: str, lang: str = WIKI_LANG) -> WikiPage | None:
    """A címhez tartozó szócikk (az átirányításokat követve), vagy None, ha nincs ilyen."""
    data = _get_json(
        f"https://{lang}.wikipedia.org/w/api.php",
        {
            "action": "query",
            "format": "json",
            "formatversion": 2,
            "redirects": 1,
            "titles": title,
            "prop": "pageprops|pageimages|info",
            "inprop": "url",
            "ppprop": "disambiguation|wikibase_item",
            "piprop": "thumbnail|original",
            "pithumbsize": WIKI_IMAGE_SIZE,
        },
    )
    pages = data.get("query", {}).get("pages") or []
    page = pages[0] if pages else None
    if not page or page.get("missing") or page.get("invalid") or page.get("ns") != 0:
        return None
    props = page.get("pageprops") or {}
    image = (page.get("thumbnail") or page.get("original") or {}).get("source")
    return WikiPage(
        title=page["title"],
        url=page.get("canonicalurl") or page["fullurl"],
        wikidata_id=props.get("wikibase_item"),
        disambiguation="disambiguation" in props,
        image_url=clean_image_url(image) if image else None,
    )


def is_human(wikidata_id: str) -> bool:
    """A Wikidata elem embert jelöl-e (P31 / instance of = Q5 / human)."""
    data = _get_json(
        "https://www.wikidata.org/w/api.php",
        {"action": "wbgetclaims", "format": "json", "entity": wikidata_id, "property": "P31", "props": ""},
    )
    for claim in data.get("claims", {}).get("P31", []):
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value") or {}
        if value.get("id") == HUMAN_QID:
            return True
    return False
