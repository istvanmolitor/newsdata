"""Elasticsearch: a cikkek indexelése, keresése és a hasonló cikkek megkeresése.

A REST API-t közvetlenül (urllib) hívjuk, így nincs verziófüggő kliens csomag. A cikkek szöveges mezőit a beépített
magyar elemző (szótövezés, stopszavak) dolgozza fel. A hasonlóság a more_like_this lekérdezés pontszáma (_score):
minél nagyobb, annál több jellemző (ritka) szót tartalmaz közösen a két cikk. A pontszám nem normált, és nem
szimmetrikus (A-hoz mért B nem feltétlenül ugyanannyi, mint B-hez mért A).
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from .config import ES_INDEX, ES_URL

TIMEOUT = 30  # másodperc


def _json_default(value):
    if isinstance(value, datetime):
        return value.isoformat()  # az ES ISO 8601 formátumot vár (a str() szóközt tesz a T helyett)
    return str(value)

TEXT_FIELDS = ["title", "lead", "content"]

INDEX_BODY = {
    "settings": {"number_of_shards": 1, "number_of_replicas": 0},
    "mappings": {
        "dynamic": "strict",
        "properties": {
            "title": {"type": "text", "analyzer": "hungarian"},
            "lead": {"type": "text", "analyzer": "hungarian"},
            "content": {"type": "text", "analyzer": "hungarian"},
            "id": {"type": "long"},
            "url": {"type": "keyword"},
            "domain": {"type": "keyword"},
            "section": {"type": "keyword"},
            "authors": {"type": "keyword"},
            "tags": {"type": "keyword"},
            "language": {"type": "keyword"},
            "published_at": {"type": "date"},
            # Az összehasonlítás időpontja: a megjelenés ideje, ennek hiányában a felvétel ideje
            "date": {"type": "date"},
        },
    },
}


class SearchError(Exception):
    """Az Elasticsearch nem érhető el, vagy hibát adott."""


def _request(method: str, path: str, body=None, ndjson: bool = False, ok_404: bool = False) -> dict | None:
    if ndjson:
        data = body.encode("utf-8")
        content_type = "application/x-ndjson"
    else:
        data = json.dumps(body, default=_json_default).encode("utf-8") if body is not None else None
        content_type = "application/json"
    request = urllib.request.Request(
        f"{ES_URL.rstrip('/')}/{path.lstrip('/')}", data=data, method=method, headers={"Content-Type": content_type}
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            raw = response.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        if ok_404 and exc.code == 404:
            return None
        detail = exc.read().decode("utf-8", "replace")[:500]
        raise SearchError(f"Elasticsearch hiba ({exc.code}): {detail}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise SearchError(f"Az Elasticsearch nem érhető el ({ES_URL}): {exc}") from exc


def ensure_index() -> bool:
    """Létrehozza az indexet, ha még nincs. Visszaadja, hogy most jött-e létre."""
    if _request("HEAD", ES_INDEX, ok_404=True) is not None:
        return False
    try:
        _request("PUT", ES_INDEX, INDEX_BODY)
    except SearchError as exc:
        if "resource_already_exists_exception" in str(exc):
            return False
        raise
    return True


def delete_index() -> None:
    _request("DELETE", ES_INDEX, ok_404=True)


def article_document(article: dict) -> dict:
    """Az adatbázis sorából (id, url, domain, title, lead, content, ...) az indexelendő dokumentum."""
    return {
        "id": article["id"],
        "title": article["title"],
        "lead": article["lead"],
        "content": article["content"],
        "url": article["url"],
        "domain": article["domain"],
        "section": article["section"],
        "authors": article["authors"],
        "tags": article["tags"],
        "language": article["language"],
        "published_at": article["published_at"],
        "date": article["published_at"] or article["created_at"],
    }


def index_articles(articles: list[dict]) -> tuple[list[int], dict[int, str]]:
    """A cikkek indexelése (felülírása) egy bulk kérésben. Visszaadja: (sikeres id-k, {hibás id: hiba})."""
    if not articles:
        return [], {}
    lines = []
    for article in articles:
        lines.append(json.dumps({"index": {"_index": ES_INDEX, "_id": str(article["id"])}}))
        lines.append(json.dumps(article_document(article), default=_json_default, ensure_ascii=False))
    result = _request("POST", "_bulk?refresh=wait_for", "\n".join(lines) + "\n", ndjson=True)
    ok, failed = [], {}
    for item in result["items"]:
        action = item["index"]
        if action.get("error"):
            failed[int(action["_id"])] = json.dumps(action["error"], ensure_ascii=False)[:500]
        else:
            ok.append(int(action["_id"]))
    return ok, failed


def delete_articles(article_ids: list[int]) -> None:
    """A törölt cikkek eltávolítása az indexből."""
    if not article_ids:
        return
    lines = [json.dumps({"delete": {"_index": ES_INDEX, "_id": str(i)}}) for i in article_ids]
    _request("POST", "_bulk?refresh=wait_for", "\n".join(lines) + "\n", ndjson=True)


def indexed_ids(after: int = 0, size: int = 10000) -> list[int]:
    """Az indexben levő cikkek id-jai növekvő sorrendben, az after utániak (lapozáshoz)."""
    body = {"size": size, "_source": False, "query": {"match_all": {}}, "sort": [{"id": "asc"}]}
    if after:
        body["search_after"] = [after]
    result = _request("POST", f"{ES_INDEX}/_search", body)
    return [int(hit["_id"]) for hit in result["hits"]["hits"]]


def search_articles(q: str, domain: str | None, limit: int, offset: int) -> tuple[list[dict], int]:
    """Szabad szavas keresés a cikkek címében, leadjében és szövegében.

    Visszaadja: ([{id, score, highlight}], találatok száma).
    """
    query: dict = {
        "bool": {
            "must": {
                "multi_match": {
                    "query": q,
                    "fields": ["title^3", "lead^2", "content"],
                    "type": "best_fields",
                    "operator": "and",
                }
            },
            # A pontos kifejezést tartalmazó cikkek előrébb kerülnek
            "should": {"multi_match": {"query": q, "fields": ["title^3", "lead^2", "content"], "type": "phrase"}},
        }
    }
    if domain:
        query["bool"]["filter"] = {"term": {"domain": domain}}
    result = _request(
        "POST",
        f"{ES_INDEX}/_search",
        {
            "from": offset,
            "size": limit,
            "_source": False,
            "track_total_hits": True,
            "query": query,
            "highlight": {
                "pre_tags": ["<mark>"],
                "post_tags": ["</mark>"],
                "encoder": "html",
                "fields": {
                    "title": {"number_of_fragments": 0},
                    "content": {"fragment_size": 160, "number_of_fragments": 2},
                    "lead": {"fragment_size": 160, "number_of_fragments": 1},
                },
            },
        },
    )
    hits = [
        {"id": int(h["_id"]), "score": h["_score"], "highlight": h.get("highlight", {})}
        for h in result["hits"]["hits"]
    ]
    return hits, result["hits"]["total"]["value"]


def similar_articles(
    article_id: int, date: datetime, window_days: int, size: int, min_score: float
) -> list[tuple[int, float]]:
    """A cikkhez hasonló cikkek a date ± window_days időablakban (more_like_this).

    Visszaadja: [(cikk id, pontszám)], a leghasonlóbb elöl; a cikk maga nem szerepel benne.
    """
    window = timedelta(days=window_days)
    result = _request(
        "POST",
        f"{ES_INDEX}/_search",
        {
            "size": size,
            "_source": False,
            "min_score": min_score,
            "query": {
                "bool": {
                    "must": {
                        "more_like_this": {
                            "fields": TEXT_FIELDS,
                            "like": [{"_index": ES_INDEX, "_id": str(article_id)}],
                            "min_term_freq": 1,
                            "min_doc_freq": 2,
                            "max_query_terms": 50,
                            "minimum_should_match": "30%",
                        }
                    },
                    "filter": {
                        "range": {"date": {"gte": (date - window).isoformat(), "lte": (date + window).isoformat()}}
                    },
                }
            },
        },
    )
    return [(int(h["_id"]), h["_score"]) for h in result["hits"]["hits"] if int(h["_id"]) != article_id]
