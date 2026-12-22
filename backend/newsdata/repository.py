"""Adatbázis-műveletek."""

import hashlib
import logging
import re
import shutil
from pathlib import Path
from urllib.parse import urlparse

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import search
from .config import (
    DATABASE_URL,
    FACES_DIR,
    HTML_DIR,
    MAX_ATTEMPTS,
    PERSON_IMAGES_DIR,
    PROJECT_ROOT,
    SIMILARITY_MAX,
    SIMILARITY_MIN_SCORE,
    SIMILARITY_WINDOW_DAYS,
    WIKI_LANG,
)
from .faces import FaceError, decode_image, detect_faces_in_url, fetch_image
from .feeds import fetch_feed
from .nlp import NlpError, analyze, is_hungarian
from .parsers import ArticleDTO, LinkType, ParseError, get_parser
from .parsers.wikipedia_org import wikipedia_title
from .scraper import domain_host, save_html, slugify, validate_url
from .wikipedia import find_page, is_human

log = logging.getLogger(__name__)

LINK_STATUS_SQL = """
    CASE
        WHEN l.downloaded_at IS NOT NULL THEN 'downloaded'
        WHEN l.attempts >= %(max)s THEN 'failed'
        ELSE 'pending'
    END
"""

STATUS_FILTERS = {
    "downloaded": "l.downloaded_at IS NOT NULL",
    "pending": "l.downloaded_at IS NULL AND l.attempts < %(max)s",
    "failed": "l.downloaded_at IS NULL AND l.attempts >= %(max)s",
}


SCHEMA_FILE = PROJECT_ROOT / "backend" / "db" / "init.sql"


def connect() -> psycopg.Connection:
    return psycopg.connect(DATABASE_URL)


def ensure_schema(conn: psycopg.Connection) -> None:
    """Lefuttatja az init.sql-t. Minden utasítás IF NOT EXISTS, így meglévő adatbázison is biztonságos,
    és létrehozza a később hozzáadott táblákat (a docker csak üres adatbázisnál futtatja)."""
    conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))


# --- Domainek ----------------------------------------------------------------


def find_domain(conn: psycopg.Connection, host: str) -> tuple[int, str] | None:
    row = conn.execute("SELECT id, slug FROM domains WHERE host = %s", (host,)).fetchone()
    return (row[0], row[1]) if row else None


def get_or_create_domain(conn: psycopg.Connection, host: str) -> tuple[int, str, bool]:
    """Visszaadja a domain (id, slug, új-e) hármasát, ha még nincs, létrehozza."""
    found = find_domain(conn, host)
    if found:
        return found[0], found[1], False

    # Ha a slug már foglalt egy másik domainnél (pl. a-b.hu és a.b.hu), számot teszünk a végére
    base = slugify(host)
    slug, n = base, 2
    while conn.execute("SELECT 1 FROM domains WHERE slug = %s", (slug,)).fetchone():
        slug, n = f"{base}-{n}", n + 1

    row = conn.execute(
        """
        INSERT INTO domains (host, slug) VALUES (%s, %s)
        ON CONFLICT (host) DO UPDATE SET host = EXCLUDED.host
        RETURNING id, slug, (xmax = 0)
        """,
        (host, slug),
    ).fetchone()
    return row[0], row[1], row[2]


def delete_domain(conn: psycopg.Connection, domain_id: int) -> int:
    """Törli a domaint a linkjeivel és csatornáival együtt, valamint a letöltött HTML fájljait
    (data/html/<slug>) és az arcképeit (data/faces/<slug>). Visszaadja a törölt linkek számát."""
    with conn.transaction():
        row = conn.execute("SELECT slug FROM domains WHERE id = %s FOR UPDATE", (domain_id,)).fetchone()
        if not row:
            raise LookupError(f"Ismeretlen domain: {domain_id}")
        slug = row[0]
        deleted = conn.execute("DELETE FROM links WHERE domain_id = %s", (domain_id,)).rowcount
        conn.execute("DELETE FROM domains WHERE id = %s", (domain_id,))  # a feeds ON DELETE CASCADE

    for base in (HTML_DIR, FACES_DIR):
        folder = (base / slug).resolve()
        if slug and folder.parent == base.resolve() and folder.is_dir():
            shutil.rmtree(folder)
    return deleted


def domain_stats(conn: psycopg.Connection, host: str | None = None) -> list[dict]:
    """Domainek linkszámai letöltési állapot szerint bontva. host megadásával csak az az egy."""
    where = "WHERE d.host = %(host)s" if host else ""
    return conn.cursor(row_factory=dict_row).execute(
        f"""
        SELECT
            d.id,
            d.host AS domain,
            d.slug,
            d.created_at,
            count(l.id) AS total,
            count(l.id) FILTER (WHERE {STATUS_FILTERS['downloaded']}) AS downloaded,
            count(l.id) FILTER (WHERE {STATUS_FILTERS['pending']}) AS pending,
            count(l.id) FILTER (WHERE {STATUS_FILTERS['failed']}) AS failed,
            (SELECT count(*) FROM articles a WHERE a.domain_id = d.id) AS articles
        FROM domains d
        LEFT JOIN links l ON l.domain_id = d.id
        {where}
        GROUP BY d.id
        ORDER BY d.host
        """,
        {"host": host, "max": MAX_ATTEMPTS},
    ).fetchall()


# --- Linkek ------------------------------------------------------------------


def classify_link(url: str, fallback: LinkType = "page") -> LinkType:
    """A link típusa a domain parsere szerint. Ha a parser csak annyit tud, hogy "page", a fallback-et adja."""
    link_type = get_parser(domain_host(url)).link_type(url)
    return fallback if link_type == "page" else link_type


def ensure_link(conn: psycopg.Connection, url: str, link_type: LinkType | None = None) -> tuple[int, str, bool]:
    """Felveszi a linket (és szükség esetén a domainjét). Visszaadja: (link id, domain slug, új-e).

    link_type nélkül a típust a domain parsere állapítja meg az URL-ből. Meglévő link típusa nem változik.
    """
    domain_id, slug, _ = get_or_create_domain(conn, domain_host(url))
    row = conn.execute(
        "INSERT INTO links (domain_id, url, type) VALUES (%s, %s, %s) ON CONFLICT (url) DO NOTHING RETURNING id",
        (domain_id, url, link_type or classify_link(url)),
    ).fetchone()
    if row:
        return row[0], slug, True
    row = conn.execute("SELECT id FROM links WHERE url = %s", (url,)).fetchone()
    return row[0], slug, False


def list_links(
    conn: psycopg.Connection,
    domain_id: int,
    status: str | None,
    limit: int,
    offset: int,
    link_type: LinkType | None = None,
) -> tuple[list[dict], int]:
    """Egy domain linkjei, legújabb elöl. Visszaadja: (linkek, összes darabszám a szűrés után)."""
    where = "l.domain_id = %(domain_id)s"
    if status:
        where += f" AND {STATUS_FILTERS[status]}"
    if link_type:
        where += " AND l.type = %(type)s"
    params = {"domain_id": domain_id, "max": MAX_ATTEMPTS, "limit": limit, "offset": offset, "type": link_type}
    cur = conn.cursor(row_factory=dict_row)
    total = cur.execute(f"SELECT count(*) AS n FROM links l WHERE {where}", params).fetchone()["n"]
    rows = cur.execute(
        f"""
        SELECT l.id, l.url, l.type, l.file_path, l.downloaded_at, l.attempts, l.last_error, l.created_at,
               {LINK_STATUS_SQL} AS status, a.id AS article_id
        FROM links l
        LEFT JOIN articles a ON a.link_id = l.id
        WHERE {where}
        ORDER BY l.id DESC
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        params,
    ).fetchall()
    return rows, total


def mark_downloaded(conn: psycopg.Connection, link_id: int, target: Path) -> None:
    conn.execute(
        """
        UPDATE links
        SET file_path = %s, downloaded_at = now(), attempts = attempts + 1, last_error = NULL
        WHERE id = %s
        """,
        (str(target.relative_to(HTML_DIR)), link_id),
    )


def mark_failed(conn: psycopg.Connection, link_id: int, error: str) -> None:
    conn.execute(
        "UPDATE links SET attempts = attempts + 1, last_error = %s WHERE id = %s",
        (error, link_id),
    )


def download_link(conn: psycopg.Connection, link_id: int, url: str, domain_slug: str) -> Path | None:
    """Letölti a linket, és rögzíti az eredményt. Siker esetén a fájl útvonalát adja vissza.

    A cikkeket (és a cikknek bizonyuló "page" linkeket) a letöltés után fel is dolgozza.
    """
    try:
        target = save_html(url, domain_slug)
    except Exception as exc:
        mark_failed(conn, link_id, str(exc))
        log.warning("HIBA  %s: %s", url, exc)
        return None
    mark_downloaded(conn, link_id, target)
    log.info("OK    %s -> %s", url, target)
    try:
        # savepoint: a feldolgozás hibája nem görgeti vissza (és nem teszi sikertelenné) a letöltést
        with conn.transaction():
            parse_link(conn, link_id)
    except Exception as exc:
        log.warning("HIBA  feldolgozás %s: %s", url, exc)
    return target


def claim_pending(
    conn: psycopg.Connection, skip_ids: list[int], only_ids: list[int] | None = None
) -> tuple[int, str, str] | None:
    """Zárol egy még le nem töltött linket a tranzakció végéig.

    A SKIP LOCKED miatt több letöltő is futhat párhuzamosan, nem töltik le ugyanazt.
    A skip_ids az ebben a futásban már megpróbált linkek, ezeket nem kérjük újra.
    only_ids megadásával csak ezek közül választ.
    """
    row = conn.execute(
        """
        SELECT l.id, l.url, d.slug
        FROM links l
        JOIN domains d ON d.id = l.domain_id
        WHERE l.downloaded_at IS NULL AND l.attempts < %(max)s AND l.id <> ALL(%(skip)s)
          AND (%(only)s::bigint[] IS NULL OR l.id = ANY(%(only)s))
        ORDER BY l.id
        LIMIT 1
        FOR UPDATE OF l SKIP LOCKED
        """,
        {"max": MAX_ATTEMPTS, "skip": skip_ids, "only": only_ids},
    ).fetchone()
    return (row[0], row[1], row[2]) if row else None


def download_pending(conn: psycopg.Connection, limit: int, only_ids: list[int] | None = None) -> tuple[int, int]:
    """Legfeljebb limit darab még le nem töltött linket letölt. Visszaadja: (sikeres, sikertelen)."""
    ok = failed = 0
    tried: list[int] = []
    for _ in range(limit):
        with conn.transaction():
            claimed = claim_pending(conn, tried, only_ids)
            if claimed is None:
                break
            link_id, url, slug = claimed
            tried.append(link_id)
            if download_link(conn, link_id, url, slug):
                ok += 1
            else:
                failed += 1
    return ok, failed


# --- RSS csatornák -----------------------------------------------------------

FEED_COLUMNS = """
    f.id, f.url, f.title, f.last_fetched_at, f.last_item_count, f.last_added, f.last_error, f.created_at,
    d.host AS domain
"""


def list_feeds(conn: psycopg.Connection, domain_id: int | None = None) -> list[dict]:
    """A regisztrált csatornák, domain_id megadásával csak az adott domainéi."""
    where = "WHERE f.domain_id = %(domain_id)s" if domain_id is not None else ""
    return conn.cursor(row_factory=dict_row).execute(
        f"""
        SELECT {FEED_COLUMNS}
        FROM feeds f JOIN domains d ON d.id = f.domain_id
        {where}
        ORDER BY d.host, f.id
        """,
        {"domain_id": domain_id},
    ).fetchall()


def get_feed(conn: psycopg.Connection, feed_id: int) -> dict | None:
    return conn.cursor(row_factory=dict_row).execute(
        f"SELECT {FEED_COLUMNS} FROM feeds f JOIN domains d ON d.id = f.domain_id WHERE f.id = %s",
        (feed_id,),
    ).fetchone()


def add_feed(conn: psycopg.Connection, domain_id: int, url: str) -> tuple[int, bool]:
    """Regisztrál egy csatornát a domainhez. Visszaadja: (feed id, új-e).

    Ha az URL már regisztrálva van (akár másik domainnél), a meglévőt adja vissza.
    """
    url = validate_url(url)
    row = conn.execute(
        "INSERT INTO feeds (domain_id, url) VALUES (%s, %s) ON CONFLICT (url) DO NOTHING RETURNING id",
        (domain_id, url),
    ).fetchone()
    if row:
        return row[0], True
    return conn.execute("SELECT id FROM feeds WHERE url = %s", (url,)).fetchone()[0], False


def delete_feed(conn: psycopg.Connection, feed_id: int) -> bool:
    """Törli a csatornát. A belőle már felvett linkek megmaradnak."""
    return conn.execute("DELETE FROM feeds WHERE id = %s", (feed_id,)).rowcount > 0


def import_feed(conn: psycopg.Connection, feed_id: int) -> dict:
    """Letölti a csatornát, és az elemeinek linkjeit felveszi a links táblába (letöltendőként).

    Az ismeretlen domainek automatikusan létrejönnek. Az eredményt a feeds sorban is rögzíti.
    Visszaadja: {"found", "added", "existing", "invalid", "new_ids", "error"}.
    """
    row = conn.execute("SELECT url FROM feeds WHERE id = %s", (feed_id,)).fetchone()
    if not row:
        raise LookupError(f"Ismeretlen csatorna: {feed_id}")
    feed_url = row[0]
    result = {"found": 0, "added": 0, "existing": 0, "invalid": 0, "new_ids": [], "error": None}

    try:
        parsed = fetch_feed(feed_url)
    except Exception as exc:
        result["error"] = str(exc)
        conn.execute(
            "UPDATE feeds SET last_fetched_at = now(), last_error = %s WHERE id = %s",
            (result["error"], feed_id),
        )
        log.warning("HIBA  csatorna %s: %s", feed_url, exc)
        return result

    result["found"] = len(parsed.links)
    with conn.transaction():
        for link in parsed.links:
            try:
                url = validate_url(link)
                # A csatorna elemei cikkek, hacsak a parser nem ismeri fel másnak (pl. rss, sitemap)
                link_id, _, is_new = ensure_link(conn, url, classify_link(url, fallback="article"))
            except ValueError:
                result["invalid"] += 1
                continue
            if is_new:
                result["added"] += 1
                result["new_ids"].append(link_id)
            else:
                result["existing"] += 1
        conn.execute(
            """
            UPDATE feeds
            SET last_fetched_at = now(), last_error = NULL, last_item_count = %s, last_added = %s,
                title = COALESCE(%s, title)
            WHERE id = %s
            """,
            (result["found"], result["added"], parsed.title, feed_id),
        )
    log.info("OK    csatorna %s: %d link, %d új", feed_url, result["found"], result["added"])
    return result


def import_all_feeds(conn: psycopg.Connection, domain_id: int | None = None) -> list[dict]:
    """Az összes (vagy egy domainhez tartozó) csatornát lekéri. Csatornánként az import_feed eredménye + id, url."""
    return [
        {"id": f["id"], "url": f["url"], **import_feed(conn, f["id"])}
        for f in list_feeds(conn, domain_id)
    ]


# --- Cikkek ------------------------------------------------------------------

# A person-wiki (személy Wikipédia-szócikke) linkekből is cikk lesz, a "page" linkekből csak, ha cikknek látszanak
PARSABLE_TYPES = ("article", "page", "person-wiki")


def parse_link(conn: psycopg.Connection, link_id: int) -> int | None:
    """A letöltött link HTML-jét a domain parserével feldolgozza, és a cikket elmenti.

    Csak "article", "page" és "person-wiki" típusú linkkel foglalkozik. Egy "page" link akkor számít cikknek, ha a
    parser a HTML alapján annak látja (og:type=article, NewsArticle JSON-LD); ilyenkor a típusa
    "article"-re változik. Visszaadja a cikk id-ját, vagy None-t, ha a link nem cikk.
    ParseError, ha a link cikk, de nem dolgozható fel.
    """
    row = conn.execute("SELECT url, type, file_path, domain_id FROM links WHERE id = %s", (link_id,)).fetchone()
    if not row:
        raise LookupError(f"Ismeretlen link: {link_id}")
    url, link_type, file_path, domain_id = row
    if link_type not in PARSABLE_TYPES:
        return None
    if not file_path:
        raise ParseError(f"A link még nincs letöltve: {url}")

    parser = get_parser(domain_host(url))
    html = (HTML_DIR / file_path).read_text(encoding="utf-8")
    if link_type == "page":
        if not parser.is_article_html(parser.soup(html)):
            return None
        conn.execute("UPDATE links SET type = 'article' WHERE id = %s", (link_id,))

    article = parser.parse_article(html, url)
    article_id = save_article(conn, link_id, domain_id, article, parser.name)
    log.info("OK    cikk %s: %s (%d kép)", url, article.title, len(article.images))
    return article_id


def save_article(conn: psycopg.Connection, link_id: int, domain_id: int, article: ArticleDTO, parser: str) -> int:
    """Elmenti (vagy felülírja) a link cikkét és a képeit. Visszaadja a cikk id-ját."""
    with conn.transaction():
        old = conn.execute("SELECT text FROM articles WHERE link_id = %s", (link_id,)).fetchone()
        article_id = conn.execute(
            """
            INSERT INTO articles (link_id, domain_id, url, title, lead, content, authors, published_at,
                                  modified_at, section, tags, language, parser)
            VALUES (%(link_id)s, %(domain_id)s, %(url)s, %(title)s, %(lead)s, %(content)s, %(authors)s,
                    %(published_at)s, %(modified_at)s, %(section)s, %(tags)s, %(language)s, %(parser)s)
            ON CONFLICT (link_id) DO UPDATE SET
                url = EXCLUDED.url, title = EXCLUDED.title, lead = EXCLUDED.lead, content = EXCLUDED.content,
                authors = EXCLUDED.authors, published_at = EXCLUDED.published_at,
                modified_at = EXCLUDED.modified_at, section = EXCLUDED.section, tags = EXCLUDED.tags,
                language = EXCLUDED.language, parser = EXCLUDED.parser, parsed_at = now()
            RETURNING id
            """,
            {
                "link_id": link_id,
                "domain_id": domain_id,
                "url": article.url,
                "title": article.title,
                "lead": article.lead,
                "content": article.content,
                "authors": article.authors,
                "published_at": article.published_at,
                "modified_at": article.modified_at,
                "section": article.section,
                "tags": article.tags,
                "language": article.language,
                "parser": parser,
            },
        ).fetchone()[0]
        # Ha a cikk szövege megváltozott, a nyelvi elemzése elavult
        conn.execute(
            """
            UPDATE articles SET nlp = NULL, nlp_status = NULL, nlp_at = NULL, nlp_error = NULL
            WHERE id = %s AND text IS DISTINCT FROM %s
            """,
            (article_id, old[0] if old else None),
        )
        # A megmaradó képek sorát frissítjük (így az arcfelismerés eredménye megmarad), a cikkből
        # eltűnt képeket az arcaikkal együtt töröljük
        removed_faces = [
            r[0]
            for r in conn.execute(
                """
                SELECT f.file_path FROM image_faces f JOIN article_images i ON i.id = f.image_id
                WHERE i.article_id = %s AND NOT (i.url = ANY(%s))
                """,
                (article_id, [i.url for i in article.images]),
            )
        ]
        conn.execute(
            "DELETE FROM article_images WHERE article_id = %s AND NOT (url = ANY(%s))",
            (article_id, [i.url for i in article.images]),
        )
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO article_images (article_id, url, caption, alt, is_main, position)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (article_id, url) DO UPDATE SET
                    caption = EXCLUDED.caption, alt = EXCLUDED.alt, is_main = EXCLUDED.is_main,
                    position = EXCLUDED.position
                """,
                [(article_id, i.url, i.caption, i.alt, i.is_main, pos) for pos, i in enumerate(article.images)],
            )
    remove_face_files(removed_faces)
    return article_id


def parse_pending(
    conn: psycopg.Connection, limit: int, domain_id: int | None = None, reparse: bool = False
) -> tuple[int, int, int]:
    """A letöltött, de még fel nem dolgozott (reparse esetén az összes) article/page linket feldolgozza.

    Visszaadja: (cikk, nem cikk, hibás).
    """
    rows = conn.execute(
        """
        SELECT l.id, l.url
        FROM links l
        LEFT JOIN articles a ON a.link_id = l.id
        WHERE l.downloaded_at IS NOT NULL AND l.type = ANY(%(types)s)
          AND (%(reparse)s OR a.id IS NULL)
          AND (%(domain_id)s::bigint IS NULL OR l.domain_id = %(domain_id)s)
        ORDER BY l.id
        LIMIT %(limit)s
        """,
        {"types": list(PARSABLE_TYPES), "reparse": reparse, "domain_id": domain_id, "limit": limit},
    ).fetchall()
    ok = skipped = failed = 0
    for link_id, url in rows:
        try:
            with conn.transaction():
                if parse_link(conn, link_id):
                    ok += 1
                else:
                    skipped += 1
        except Exception as exc:
            failed += 1
            log.warning("HIBA  feldolgozás %s: %s", url, exc)
    return ok, skipped, failed


def reclassify_links(conn: psycopg.Connection, domain_id: int | None = None) -> int:
    """A "page" típusú linkek típusát a parserek URL-szabályai alapján újra megállapítja.

    Visszaadja a módosított linkek számát.
    """
    rows = conn.execute(
        "SELECT id, url FROM links WHERE type = 'page' AND (%(d)s::bigint IS NULL OR domain_id = %(d)s)",
        {"d": domain_id},
    ).fetchall()
    changed = [(new, link_id) for link_id, url in rows if (new := classify_link(url)) != "page"]
    if changed:
        with conn.cursor() as cur:
            cur.executemany("UPDATE links SET type = %s WHERE id = %s", changed)
    return len(changed)


ARTICLE_LIST_COLUMNS = """
    a.id, a.link_id, a.url, a.title, a.lead, a.authors, a.published_at, a.section, a.parser, a.parsed_at,
    d.host AS domain,
    (SELECT i.url FROM article_images i WHERE i.article_id = a.id ORDER BY i.position LIMIT 1) AS image_url,
    (SELECT count(*) FROM article_images i WHERE i.article_id = a.id) AS image_count
"""


def list_articles(
    conn: psycopg.Connection,
    limit: int,
    offset: int,
    domain_id: int | None = None,
    q: str | None = None,
    person_id: int | None = None,
) -> tuple[list[dict], int]:
    """Cikkek a legfrissebb megjelenésű elöl, opcionálisan domainre, címre/leadre (q) és az említett
    személyre szűrve.

    Visszaadja: (cikkek, összes darabszám a szűrés után).
    """
    where = "(%(domain_id)s::bigint IS NULL OR a.domain_id = %(domain_id)s)"
    if q:
        where += " AND (a.title ILIKE %(q)s OR a.lead ILIKE %(q)s)"
    if person_id is not None:
        where += " AND EXISTS (SELECT 1 FROM article_persons ap WHERE ap.article_id = a.id AND ap.person_id = %(person_id)s)"
    params = {
        "domain_id": domain_id,
        "person_id": person_id,
        "q": f"%{q}%" if q else None,
        "limit": limit,
        "offset": offset,
    }
    cur = conn.cursor(row_factory=dict_row)
    total = cur.execute(f"SELECT count(*) AS n FROM articles a WHERE {where}", params).fetchone()["n"]
    rows = cur.execute(
        f"""
        SELECT {ARTICLE_LIST_COLUMNS}
        FROM articles a JOIN domains d ON d.id = a.domain_id
        WHERE {where}
        ORDER BY a.published_at DESC NULLS LAST, a.id DESC
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        params,
    ).fetchall()
    return rows, total


def get_article(conn: psycopg.Connection, article_id: int) -> dict | None:
    """Egy cikk teljes tartalommal és a képeivel."""
    cur = conn.cursor(row_factory=dict_row)
    article = cur.execute(
        f"""
        SELECT {ARTICLE_LIST_COLUMNS}, a.content, a.modified_at, a.tags, a.language,
               a.nlp_status, a.nlp_at, a.nlp_error, a.nlp->>'model' AS nlp_model,
               jsonb_array_length(a.nlp->'sentences') AS sentence_count,
               (SELECT count(*) FROM jsonb_array_elements(a.nlp->'tokens') t WHERE t->>'pos' <> 'PUNCT') AS word_count,
               COALESCE(a.nlp->'entities', '[]') AS entities
        FROM articles a JOIN domains d ON d.id = a.domain_id
        WHERE a.id = %s
        """,
        (article_id,),
    ).fetchone()
    if article:
        article["images"] = cur.execute(
            """
            SELECT i.id, i.url, i.caption, i.alt, i.is_main, i.has_face, i.faces_checked_at, i.face_error,
                   COALESCE(
                       (SELECT json_agg(json_build_object('id', f.id, 'x', f.x, 'y', f.y, 'width', f.width,
                                                          'height', f.height, 'score', f.score)
                                        ORDER BY f.score DESC)
                        FROM image_faces f WHERE f.image_id = i.id),
                       '[]'
                   ) AS faces
            FROM article_images i WHERE i.article_id = %s ORDER BY i.position
            """,
            (article_id,),
        ).fetchall()
        article["persons"] = cur.execute(
            """
            SELECT p.id, p.name, p.wikipedia_url, ap.mentions
            FROM article_persons ap JOIN persons p ON p.id = ap.person_id
            WHERE ap.article_id = %s
            ORDER BY ap.mentions DESC, p.name
            """,
            (article_id,),
        ).fetchall()
    return article


# --- Elasticsearch: indexelés, keresés, hasonló cikkek -------------------------

ES_DOCUMENT_SQL = """
    SELECT a.id, a.url, d.host AS domain, a.title, a.lead, a.content, a.section, a.authors, a.tags, a.language,
           a.published_at, a.created_at
    FROM articles a JOIN domains d ON d.id = a.domain_id
"""


def index_pending(
    conn: psycopg.Connection, limit: int, domain_id: int | None = None, reindex: bool = False, batch: int = 200
) -> tuple[int, int]:
    """A még nem indexelt, illetve az indexelés óta újra feldolgozott (reindex esetén az összes) cikk
    indexelése az Elasticsearch-ben. Visszaadja: (indexelt, hibás). SearchError, ha az ES nem érhető el."""
    search.ensure_index()
    ids = [
        r[0]
        for r in conn.execute(
            """
            SELECT id FROM articles
            WHERE (%(reindex)s OR es_indexed_at IS NULL OR es_indexed_at < parsed_at)
              AND (%(domain_id)s::bigint IS NULL OR domain_id = %(domain_id)s)
            ORDER BY id
            LIMIT %(limit)s
            """,
            {"reindex": reindex, "domain_id": domain_id, "limit": limit},
        )
    ]
    indexed = failed = 0
    for start in range(0, len(ids), batch):
        ok, errors = index_ids(conn, ids[start : start + batch])
        indexed += len(ok)
        failed += len(errors)
        log.info("Indexelve: %d / %d cikk", indexed + failed, len(ids))
    return indexed, failed


def index_ids(conn: psycopg.Connection, ids: list[int]) -> tuple[list[int], dict[int, str]]:
    """A megadott cikkek indexelése egy bulk kérésben. Visszaadja: (sikeres id-k, {hibás id: hiba})."""
    # A dokumentum az indexelés kezdetének állapota: ha közben újra feldolgozzák, a parsed_at későbbi lesz
    started = conn.execute("SELECT now()").fetchone()[0]
    rows = conn.cursor(row_factory=dict_row).execute(f"{ES_DOCUMENT_SQL} WHERE a.id = ANY(%s)", (ids,)).fetchall()
    ok, errors = search.index_articles(rows)
    with conn.transaction():
        conn.execute("UPDATE articles SET es_indexed_at = %s, es_error = NULL WHERE id = ANY(%s)", (started, ok))
        with conn.cursor() as cur:
            cur.executemany("UPDATE articles SET es_error = %s WHERE id = %s", [(e, i) for i, e in errors.items()])
    for article_id, error in errors.items():
        log.warning("HIBA  indexelés cikk %s: %s", article_id, error)
    return ok, errors


def refresh_article_similarities(conn: psycopg.Connection, article_id: int) -> int:
    """Egy cikk indexelése (ha még nincs indexelve, vagy azóta újra feldolgozták) és a hasonló cikkeinek
    megkeresése. LookupError, ha a cikk nem létezik; SearchError, ha az indexelés nem sikerült."""
    row = conn.execute(
        "SELECT es_indexed_at IS NOT NULL AND es_indexed_at >= parsed_at FROM articles WHERE id = %s", (article_id,)
    ).fetchone()
    if not row:
        raise LookupError(f"Ismeretlen cikk: {article_id}")
    if not row[0]:
        search.ensure_index()
        _, errors = index_ids(conn, [article_id])
        if errors:
            raise search.SearchError(errors[article_id])
    return find_similar_articles(conn, article_id)


def prune_index(conn: psycopg.Connection) -> int:
    """Az adatbázisból már törölt cikkek eltávolítása az indexből. Visszaadja a törölt dokumentumok számát."""
    removed, after = 0, 0
    while ids := search.indexed_ids(after):
        existing = {r[0] for r in conn.execute("SELECT id FROM articles WHERE id = ANY(%s)", (ids,))}
        orphans = [i for i in ids if i not in existing]
        search.delete_articles(orphans)
        removed += len(orphans)
        after = ids[-1]
    return removed


def find_similar_articles(conn: psycopg.Connection, article_id: int) -> int:
    """Az Elasticsearch-ben megkeresi a cikkhez hasonló cikkeket (a megjelenésétől számított
    ± SIMILARITY_WINDOW_DAYS napon belül), és felülírja vele a cikk article_similarities sorait.
    Visszaadja a hasonló cikkek számát. LookupError, ha a cikk nincs indexelve."""
    row = conn.execute(
        "SELECT COALESCE(published_at, created_at), es_indexed_at FROM articles WHERE id = %s", (article_id,)
    ).fetchone()
    if not row:
        raise LookupError(f"Ismeretlen cikk: {article_id}")
    date, indexed_at = row
    if indexed_at is None:
        raise LookupError(f"A cikk még nincs indexelve: {article_id}")
    hits = search.similar_articles(article_id, date, SIMILARITY_WINDOW_DAYS, SIMILARITY_MAX, SIMILARITY_MIN_SCORE)
    # Az indexben maradt, de az adatbázisból már törölt cikkek kimaradnak
    existing = {r[0] for r in conn.execute("SELECT id FROM articles WHERE id = ANY(%s)", ([i for i, _ in hits],))}
    hits = [(i, score) for i, score in hits if i in existing]
    with conn.transaction():
        conn.execute("DELETE FROM article_similarities WHERE article_id = %s", (article_id,))
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO article_similarities (article_id, similar_article_id, score) VALUES (%s, %s, %s)",
                [(article_id, i, score) for i, score in hits],
            )
        conn.execute("UPDATE articles SET similar_at = now() WHERE id = %s", (article_id,))
    return len(hits)


def find_pending_similarities(
    conn: psycopg.Connection, limit: int, domain_id: int | None = None, recompute: bool = False
) -> tuple[int, int, int]:
    """Az indexelt, de még nem vizsgált, illetve azóta újraindexelt (recompute esetén az összes indexelt) cikkek
    hasonló cikkeinek megkeresése és mentése. Visszaadja: (cikk, kapcsolat, hibás)."""
    rows = conn.execute(
        """
        SELECT id FROM articles
        WHERE es_indexed_at IS NOT NULL
          AND (%(recompute)s OR similar_at IS NULL OR similar_at < es_indexed_at)
          AND (%(domain_id)s::bigint IS NULL OR domain_id = %(domain_id)s)
        ORDER BY id
        LIMIT %(limit)s
        """,
        {"recompute": recompute, "domain_id": domain_id, "limit": limit},
    ).fetchall()
    articles = links = failed = 0
    for n, (article_id,) in enumerate(rows, 1):
        try:
            links += find_similar_articles(conn, article_id)
            articles += 1
        except search.SearchError:
            raise
        except Exception as exc:
            failed += 1
            log.warning("HIBA  hasonló cikkek %s: %s", article_id, exc)
        if n % 100 == 0:
            log.info("Hasonló cikkek: %d / %d cikk", n, len(rows))
    return articles, links, failed


def similar_articles(conn: psycopg.Connection, article_id: int, limit: int = 20) -> list[dict]:
    """A cikkhez hasonló cikkek, a leghasonlóbb elöl. Mindkét irányú kapcsolatot figyelembe veszi (a később
    megjelent cikkek a korábbiakhoz mérve kerülnek be), páronként a nagyobb pontszámmal."""
    return (
        conn.cursor(row_factory=dict_row)
        .execute(
            f"""
            WITH s AS (
                SELECT other_id, max(score) AS score
                FROM (
                    SELECT similar_article_id AS other_id, score FROM article_similarities WHERE article_id = %(id)s
                    UNION ALL
                    SELECT article_id, score FROM article_similarities WHERE similar_article_id = %(id)s
                ) pairs
                GROUP BY other_id
            )
            SELECT {ARTICLE_LIST_COLUMNS}, s.score
            FROM s JOIN articles a ON a.id = s.other_id JOIN domains d ON d.id = a.domain_id
            ORDER BY s.score DESC
            LIMIT %(limit)s
            """,
            {"id": article_id, "limit": limit},
        )
        .fetchall()
    )


def search_articles(
    conn: psycopg.Connection, q: str, limit: int, offset: int, domain: str | None = None
) -> tuple[list[dict], int]:
    """Szabad szavas keresés az Elasticsearch-ben (cím, lead, szöveg), a legrelevánsabb elöl.
    Visszaadja: (cikkek score és highlight mezővel, találatok száma). SearchError, ha az ES nem érhető el."""
    hits, total = search.search_articles(q, domain, limit, offset)
    rows = {
        r["id"]: r
        for r in conn.cursor(row_factory=dict_row).execute(
            f"""
            SELECT {ARTICLE_LIST_COLUMNS}
            FROM articles a JOIN domains d ON d.id = a.domain_id
            WHERE a.id = ANY(%s)
            """,
            ([h["id"] for h in hits],),
        )
    }
    items = []
    for hit in hits:
        if row := rows.get(hit["id"]):  # az indexben maradt, de már törölt cikkek kimaradnak
            items.append({**row, "score": hit["score"], "highlight": hit["highlight"]})
    return items, total


IMAGE_FACE_FILTERS = {
    "yes": "i.has_face",
    "no": "NOT i.has_face",
    "unchecked": "i.faces_checked_at IS NULL",
    "error": "i.face_error IS NOT NULL",
}


def list_images(
    conn: psycopg.Connection,
    limit: int,
    offset: int,
    domain_id: int | None = None,
    q: str | None = None,
    face: str | None = None,
) -> tuple[list[dict], int]:
    """A cikkek képei a legfrissebb cikkéi elöl, opcionálisan domainre, szövegre (képaláírás, alt szöveg,
    cikkcím) és az arcfelismerés eredményére (IMAGE_FACE_FILTERS) szűrve.

    Visszaadja: (képek, összes darabszám a szűrés után).
    """
    where = "(%(domain_id)s::bigint IS NULL OR a.domain_id = %(domain_id)s)"
    if q:
        where += " AND (i.caption ILIKE %(q)s OR i.alt ILIKE %(q)s OR a.title ILIKE %(q)s)"
    if face:
        where += f" AND {IMAGE_FACE_FILTERS[face]}"
    params = {"domain_id": domain_id, "q": f"%{q}%" if q else None, "limit": limit, "offset": offset}
    cur = conn.cursor(row_factory=dict_row)
    total = cur.execute(
        f"SELECT count(*) AS n FROM article_images i JOIN articles a ON a.id = i.article_id WHERE {where}", params
    ).fetchone()["n"]
    rows = cur.execute(
        f"""
        SELECT i.id, i.url, i.caption, i.alt, i.is_main, i.has_face, i.faces_checked_at, i.face_error,
               a.id AS article_id, a.title AS article_title, a.published_at, d.host AS domain,
               COALESCE((SELECT array_agg(f.id ORDER BY f.score DESC) FROM image_faces f WHERE f.image_id = i.id),
                        '{{}}') AS face_ids
        FROM article_images i
        JOIN articles a ON a.id = i.article_id
        JOIN domains d ON d.id = a.domain_id
        WHERE {where}
        ORDER BY a.published_at DESC NULLS LAST, a.id DESC, i.position
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        params,
    ).fetchall()
    return rows, total


# --- Arcfelismerés -----------------------------------------------------------


def remove_face_files(paths: list[str]) -> None:
    for rel in paths:
        try:
            (FACES_DIR / rel).unlink(missing_ok=True)
        except OSError as exc:
            log.warning("Az arckép nem törölhető: %s (%s)", rel, exc)


def face_file(conn: psycopg.Connection, face_id: int) -> Path | None:
    """Az arckép fájlja, vagy None, ha nincs ilyen arc."""
    row = conn.execute("SELECT file_path FROM image_faces WHERE id = %s", (face_id,)).fetchone()
    return FACES_DIR / row[0] if row else None


def detect_image_faces(conn: psycopg.Connection, image_id: int) -> int | None:
    """Letölti a képet, megkeresi rajta az arcokat, a kivágott arcképeket a data/faces/<domain slug>/
    mappába menti, és frissíti az article_images.has_face mezőt és az image_faces táblát.

    Visszaadja a talált arcok számát, vagy None-t, ha a kép nem tölthető le / nem dekódolható.
    LookupError, ha nincs ilyen kép.
    """
    row = conn.execute(
        """
        SELECT i.url, d.slug FROM article_images i
        JOIN articles a ON a.id = i.article_id JOIN domains d ON d.id = a.domain_id
        WHERE i.id = %s
        """,
        (image_id,),
    ).fetchone()
    if not row:
        raise LookupError(f"Ismeretlen kép: {image_id}")
    url, slug = row

    try:
        faces = detect_faces_in_url(url)
    except FaceError as exc:
        conn.execute(
            "UPDATE article_images SET has_face = NULL, faces_checked_at = now(), face_error = %s WHERE id = %s",
            (str(exc), image_id),
        )
        log.warning("HIBA  arcfelismerés %s: %s", url, exc)
        return None

    old_files = [r[0] for r in conn.execute("SELECT file_path FROM image_faces WHERE image_id = %s", (image_id,))]
    written: list[str] = []
    try:
        with conn.transaction():
            conn.execute("DELETE FROM image_faces WHERE image_id = %s", (image_id,))
            for n, face in enumerate(faces):
                rel = f"{slug}/{image_id // 1000}/{image_id}_{n}.jpg"
                target = FACES_DIR / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(face.jpeg)
                written.append(rel)
                conn.execute(
                    """
                    INSERT INTO image_faces (image_id, file_path, x, y, width, height, score)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (image_id, rel, face.x, face.y, face.width, face.height, face.score),
                )
            conn.execute(
                "UPDATE article_images SET has_face = %s, faces_checked_at = now(), face_error = NULL WHERE id = %s",
                (bool(faces), image_id),
            )
    except Exception:
        remove_face_files([p for p in written if p not in old_files])
        raise
    remove_face_files([p for p in old_files if p not in written])
    log.info("OK    %d arc: %s", len(faces), url)
    return len(faces)


def detect_pending_faces(
    conn: psycopg.Connection, limit: int, domain_id: int | None = None, recheck: bool = False
) -> tuple[int, int, int]:
    """A még nem vizsgált (recheck esetén az összes) kép arcfelismerése.

    Visszaadja: (arcot tartalmazó képek, arc nélküli képek, hibás képek).
    """
    rows = conn.execute(
        """
        SELECT i.id FROM article_images i JOIN articles a ON a.id = i.article_id
        WHERE (%(recheck)s OR i.faces_checked_at IS NULL)
          AND (%(domain_id)s::bigint IS NULL OR a.domain_id = %(domain_id)s)
        ORDER BY i.id
        LIMIT %(limit)s
        """,
        {"recheck": recheck, "domain_id": domain_id, "limit": limit},
    ).fetchall()
    with_face = without_face = failed = 0
    for (image_id,) in rows:
        try:
            with conn.transaction():  # képenként véglegesítünk
                n = detect_image_faces(conn, image_id)
        except Exception as exc:
            log.warning("HIBA  arcfelismerés, kép %s: %s", image_id, exc)
            n = None
        if n is None:
            failed += 1
        elif n:
            with_face += 1
        else:
            without_face += 1
    return with_face, without_face, failed


# --- Nyelvi elemzés ----------------------------------------------------------


def article_text(conn: psycopg.Connection, article_id: int) -> str | None:
    """A cikk sima szövege (cím, lead, törzs), vagy None, ha nincs ilyen cikk."""
    row = conn.execute("SELECT text FROM articles WHERE id = %s", (article_id,)).fetchone()
    return row[0] if row else None


def article_nlp(conn: psycopg.Connection, article_id: int) -> dict | None:
    """A cikk szövege és a teljes elemzés eredménye, vagy None, ha nincs ilyen cikk."""
    return (
        conn.cursor(row_factory=dict_row)
        .execute(
            "SELECT id, language, text, nlp_status, nlp_at, nlp_error, nlp FROM articles WHERE id = %s",
            (article_id,),
        )
        .fetchone()
    )


def analyze_article(conn: psycopg.Connection, article_id: int) -> str:
    """A cikk szövegét, ha magyar nyelvű, a HuSpaCy-vel elemzi, és az eredményt az articles.nlp mezőbe menti.

    Visszaadja az új nlp_status értéket ('done', 'skipped' vagy 'error'). LookupError, ha nincs ilyen cikk.
    """
    row = conn.execute("SELECT url, language, text FROM articles WHERE id = %s", (article_id,)).fetchone()
    if not row:
        raise LookupError(f"Ismeretlen cikk: {article_id}")
    url, language, text = row

    result, error = None, None
    if not is_hungarian(language, text):
        status = "skipped"
    else:
        try:
            result = analyze(text)
            status = "done"
        except NlpError:
            raise  # a modell hiánya nem a cikk hibája, nem jelöljük meg
        except Exception as exc:
            status, error = "error", str(exc) or type(exc).__name__
            log.warning("HIBA  elemzés %s: %s", url, error)

    conn.execute(
        """
        UPDATE articles SET nlp = %s, nlp_status = %s, nlp_at = now(), nlp_error = %s
        WHERE id = %s AND text = %s
        """,
        (Jsonb(result) if result else None, status, error, article_id, text),
    )
    if status == "done":
        log.info("OK    elemzés %s: %d token, %d entitás", url, len(result["tokens"]), len(result["entities"]))
    return status


def analyze_pending(
    conn: psycopg.Connection, limit: int, domain_id: int | None = None, reanalyze: bool = False
) -> tuple[int, int, int]:
    """A még nem elemzett (reanalyze esetén az összes) cikk nyelvi elemzése.

    Visszaadja: (elemzett, nem magyar, hibás). NlpError, ha a modell nem tölthető be.
    """
    rows = conn.execute(
        """
        SELECT id FROM articles
        WHERE (%(reanalyze)s OR nlp_status IS NULL)
          AND (%(domain_id)s::bigint IS NULL OR domain_id = %(domain_id)s)
        ORDER BY id
        LIMIT %(limit)s
        """,
        {"reanalyze": reanalyze, "domain_id": domain_id, "limit": limit},
    ).fetchall()
    counts = {"done": 0, "skipped": 0, "error": 0}
    for (article_id,) in rows:
        with conn.transaction():  # cikkenként véglegesítünk
            counts[analyze_article(conn, article_id)] += 1
    return counts["done"], counts["skipped"], counts["error"]


# --- Személyek ---------------------------------------------------------------

PERSON_NAME_RE = re.compile(r"^[^\W\d_][\w.'’-]*(?: [\w.'’-]+)*$")


def clean_person_name(name: str) -> str | None:
    """Az entitás szótári alakja egységesítve (szóközök, szélső írásjelek). None, ha nem tűnik névnek:
    minden szavának nagybetűvel kell kezdődnie, és legalább egy kétbetűs szót kell tartalmaznia."""
    name = " ".join(name.split()).strip(" .,;:!?\"'„”“()[]-–")
    if not name or not PERSON_NAME_RE.match(name):
        return None
    words = name.split()
    if not all(w[0].isupper() for w in words) or not any(len(w.strip(".")) >= 2 for w in words):
        return None
    return name


def _matches_name_part(word: str, part: str) -> bool:
    """Egy önálló vezetéknév (vagy angol családnév) a teljes név egyik szava-e. Toleráns a rossz
    lemmatizálással szemben, ha legfeljebb egy rövid rag maradt a szó végén (Felmérit ~ Felméri)."""
    return word == part or (len(part) >= 4 and word.startswith(part) and len(word) - len(part) <= 2)


def article_person_mentions(entities: list[dict]) -> dict[str, int]:
    """A cikk PER entitásai névenként megszámolva. Csak a legalább kéttagú nevekből lesz személy; az
    egyszavas nevek (Orbán, Trump) a cikkben szereplő teljes névhez (Orbán Viktor, Donald Trump) számítanak,
    ha annak első vagy utolsó szava, és pontosan egy ilyen teljes név van, különben kimaradnak."""
    counts: dict[str, int] = {}
    for e in entities:
        if e.get("label") == "PER" and (name := clean_person_name(e.get("lemma") or e.get("text") or "")):
            counts[name] = counts.get(name, 0) + 1

    full_names = [n for n in counts if " " in n]
    result = {name: counts[name] for name in full_names}
    for name, n in counts.items():
        if " " in name:
            continue
        candidates = [
            f for f in full_names
            if _matches_name_part(name, f.split()[0]) or _matches_name_part(name, f.split()[-1])
        ]
        if len(candidates) == 1:
            result[candidates[0]] += n
    return result


def get_or_create_person(conn: psycopg.Connection, name: str) -> tuple[int, bool]:
    """Visszaadja a személy (id, új-e) párosát, ha még nincs, létrehozza."""
    row = conn.execute(
        "INSERT INTO persons (name) VALUES (%s) ON CONFLICT (name) DO NOTHING RETURNING id", (name,)
    ).fetchone()
    if row:
        return row[0], True
    return conn.execute("SELECT id FROM persons WHERE name = %s", (name,)).fetchone()[0], False


def extract_article_persons(conn: psycopg.Connection, article_id: int) -> tuple[int, int]:
    """A cikk elemzéséből kigyűjti a személyeket: létrehozza a hiányzókat a persons táblában, és újraírja
    a cikk article_persons kapcsolatait. Visszaadja: (a cikk személyei, ebből új személy)."""
    row = conn.execute(
        "SELECT COALESCE(nlp->'entities', '[]') FROM articles WHERE id = %s AND nlp_status = 'done'",
        (article_id,),
    ).fetchone()
    mentions = article_person_mentions(row[0]) if row else {}

    conn.execute("DELETE FROM article_persons WHERE article_id = %s", (article_id,))
    created = 0
    for name, n in mentions.items():
        person_id, is_new = get_or_create_person(conn, name)
        created += is_new
        conn.execute(
            "INSERT INTO article_persons (article_id, person_id, mentions) VALUES (%s, %s, %s)",
            (article_id, person_id, n),
        )
    conn.execute("UPDATE articles SET persons_at = now() WHERE id = %s", (article_id,))
    return len(mentions), created


def extract_pending_persons(
    conn: psycopg.Connection, limit: int, domain_id: int | None = None, rebuild: bool = False
) -> tuple[int, int, int]:
    """A még fel nem dolgozott, vagy azóta újraelemzett (rebuild esetén az összes) elemzett cikk személyeinek
    kigyűjtése. A végén törli azokat a személyeket, akik már egy cikkben sem szerepelnek (és nincs Wikipédia
    linkjük). Visszaadja: (feldolgozott cikkek, kapcsolatok, új személyek)."""
    rows = conn.execute(
        """
        SELECT id FROM articles
        WHERE nlp_status = 'done'
          AND (%(rebuild)s OR persons_at IS NULL OR persons_at < nlp_at)
          AND (%(domain_id)s::bigint IS NULL OR domain_id = %(domain_id)s)
        ORDER BY id
        LIMIT %(limit)s
        """,
        {"rebuild": rebuild, "domain_id": domain_id, "limit": limit},
    ).fetchall()
    links = created = 0
    for (article_id,) in rows:
        with conn.transaction():  # cikkenként véglegesítünk
            n, c = extract_article_persons(conn, article_id)
        links += n
        created += c
    # A már egy cikkben sem szereplő személyek törlése, kivéve, ha kézzel megadott Wikipédia linkjük van
    conn.execute(
        """
        DELETE FROM persons p
        WHERE p.wikipedia_url IS NULL
          AND NOT EXISTS (SELECT 1 FROM article_persons ap WHERE ap.person_id = p.id)
        """
    )
    return len(rows), links, created


PERSON_COLUMNS = """
    p.id, p.name, p.wikipedia_url, p.wiki_status, p.wiki_checked_at, p.created_at,
    (SELECT pi.id FROM person_images pi WHERE pi.person_id = p.id ORDER BY pi.id LIMIT 1) AS image_id
"""


def list_persons(
    conn: psycopg.Connection, limit: int, offset: int, q: str | None = None
) -> tuple[list[dict], int]:
    """A személyek a legtöbb cikkben szereplő elöl, opcionálisan névre (q) szűrve.

    Visszaadja: (személyek, összes darabszám a szűrés után).
    """
    where = "p.name ILIKE %(q)s" if q else "TRUE"
    params = {"q": f"%{q}%" if q else None, "limit": limit, "offset": offset}
    cur = conn.cursor(row_factory=dict_row)
    total = cur.execute(f"SELECT count(*) AS n FROM persons p WHERE {where}", params).fetchone()["n"]
    rows = cur.execute(
        f"""
        SELECT {PERSON_COLUMNS},
               count(ap.article_id) AS article_count, COALESCE(sum(ap.mentions), 0) AS mention_count
        FROM persons p LEFT JOIN article_persons ap ON ap.person_id = p.id
        WHERE {where}
        GROUP BY p.id
        ORDER BY article_count DESC, mention_count DESC, p.name
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        params,
    ).fetchall()
    return rows, total


def get_person(conn: psycopg.Connection, person_id: int) -> dict | None:
    return conn.cursor(row_factory=dict_row).execute(
        f"""
        SELECT {PERSON_COLUMNS},
               count(ap.article_id) AS article_count, COALESCE(sum(ap.mentions), 0) AS mention_count
        FROM persons p LEFT JOIN article_persons ap ON ap.person_id = p.id
        WHERE p.id = %s
        GROUP BY p.id
        """,
        (person_id,),
    ).fetchone()


def update_person(conn: psycopg.Connection, person_id: int, wikipedia_url: str | None) -> bool:
    """A Wikipédia link kézi beállítása. Ha a link megváltozott, a Wikipédia-keresés eredménye törlődik,
    így a következő make wiki a szócikket felveszi a linkek közé, és lementi a képét; link nélkül a
    Wikipédiáról származó képek is törlődnek."""
    with conn.transaction():
        row = conn.execute("SELECT wikipedia_url FROM persons WHERE id = %s FOR UPDATE", (person_id,)).fetchone()
        if not row:
            return False
        if row[0] == wikipedia_url:
            return True
        conn.execute(
            "UPDATE persons SET wikipedia_url = %s, wiki_status = NULL, wiki_checked_at = NULL WHERE id = %s",
            (wikipedia_url, person_id),
        )
        removed = [] if wikipedia_url else delete_person_images(conn, person_id, source="wikipedia")
    remove_person_image_files(removed)
    return True


# --- Személyek Wikipédia-szócikkei -----------------------------------------------


def remove_person_image_files(paths: list[str]) -> None:
    for rel in paths:
        try:
            (PERSON_IMAGES_DIR / rel).unlink(missing_ok=True)
        except OSError as exc:
            log.warning("A személy képe nem törölhető: %s (%s)", rel, exc)


def delete_person_images(
    conn: psycopg.Connection, person_id: int, source: str, keep_url: str | None = None
) -> list[str]:
    """Törli a személy adott forrásból származó képeinek sorait (keep_url kivételével). A fájlokat nem
    törli, a törölt fájlok útvonalait adja vissza (remove_person_image_files, a tranzakció után)."""
    return [
        r[0]
        for r in conn.execute(
            """
            DELETE FROM person_images
            WHERE person_id = %s AND source = %s AND url IS DISTINCT FROM %s
            RETURNING file_path
            """,
            (person_id, source, keep_url),
        )
    ]


def person_image_file(conn: psycopg.Connection, image_id: int) -> Path | None:
    """A személy képének fájlja, vagy None, ha nincs ilyen kép."""
    row = conn.execute("SELECT file_path FROM person_images WHERE id = %s", (image_id,)).fetchone()
    return PERSON_IMAGES_DIR / row[0] if row else None


IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".gif")


def save_person_image(conn: psycopg.Connection, person_id: int, url: str, source: str = "wikipedia") -> bool:
    """Letölti a képet a data/persons/ mappába, és felveszi a person_images táblába; az ugyanabból a
    forrásból származó korábbi képeket (pl. a szócikk régi képét) törli. Visszaadja, hogy új kép-e.
    FaceError, ha a kép nem tölthető le."""
    if conn.execute(
        "SELECT 1 FROM person_images WHERE person_id = %s AND url = %s", (person_id, url)
    ).fetchone():
        return False

    data = fetch_image(url)
    try:
        height, width = decode_image(data).shape[:2]
    except FaceError:
        width = height = None  # pl. SVG vagy GIF: elmentjük, de a mérete ismeretlen
    ext = Path(urlparse(url).path).suffix.lower()
    ext = ".jpg" if ext == ".jpeg" else ext if ext in IMAGE_EXTENSIONS else ".img"
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]
    rel = f"{person_id // 1000}/{person_id}_{digest}{ext}"
    target = PERSON_IMAGES_DIR / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    try:
        with conn.transaction():
            removed = delete_person_images(conn, person_id, source, keep_url=url)
            conn.execute(
                """
                INSERT INTO person_images (person_id, url, file_path, width, height, source)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (person_id, url, rel, width, height, source),
            )
    except Exception:
        target.unlink(missing_ok=True)
        raise
    remove_person_image_files([p for p in removed if p != rel])
    return True


def link_person_wikipedia(conn: psycopg.Connection, person_id: int) -> tuple[str, int | None]:
    """Megkeresi a személy Wikipédia-szócikkét: ha még nincs linkje, a neve alapján (pontos cím, az
    egyértelműsítő lapok és a nem emberről szóló szócikkek kimaradnak), ha van, a link alapján.
    Találat esetén kitölti a wikipedia_url-t, a szócikket person-wiki linkként felveszi a links táblába
    (letöltendőként; letöltés után cikk lesz belőle), és lementi a szócikk fő képét.

    Visszaadja: (wiki_status, a person-wiki link id-ja, ha új link). LookupError, ha nincs ilyen személy;
    WikiError, ha a Wikipédia nem érhető el (ilyenkor a személyt nem jelöli meg, a következő futás újrapróbálja).
    """
    row = conn.execute("SELECT name, wikipedia_url FROM persons WHERE id = %s", (person_id,)).fetchone()
    if not row:
        raise LookupError(f"Ismeretlen személy: {person_id}")
    name, manual_url = row

    if manual_url:
        # Kézzel megadott link: nem ellenőrizzük, csak az átirányítást követjük, és a képet keressük
        host = urlparse(manual_url).hostname or ""
        lang = host.split(".")[0] if host.endswith(".wikipedia.org") else WIKI_LANG
        page = find_page(wikipedia_title(manual_url) or name, lang)
        status = "found" if page else "not_found"
    else:
        page = find_page(name)
        if page is None:
            status = "not_found"
        elif page.disambiguation:
            status = "disambiguation"
        elif not page.wikidata_id or not is_human(page.wikidata_id):
            status = "not_person"
        else:
            status = "found"

    new_link_id = None
    url = (manual_url or page.url) if status == "found" else manual_url
    if url:
        link_id, _, is_new = ensure_link(conn, url, "person-wiki")
        # Egy már meglévő (pl. page típusú) link is személy-szócikk lesz
        conn.execute("UPDATE links SET type = 'person-wiki' WHERE id = %s AND type <> 'person-wiki'", (link_id,))
        new_link_id = link_id if is_new else None
    conn.execute(
        "UPDATE persons SET wikipedia_url = %s, wiki_status = %s, wiki_checked_at = now() WHERE id = %s",
        (url, status, person_id),
    )

    if status == "found" and page.image_url:
        try:
            if save_person_image(conn, person_id, page.image_url):
                log.info("OK    kép %s: %s", name, page.image_url)
        except Exception as exc:
            log.warning("HIBA  kép %s (%s): %s", name, page.image_url, exc)
    log.info("%-5s %s%s", "OK" if status == "found" else "--", name, f" -> {url}" if url else f" ({status})")
    return status, new_link_id


def link_pending_persons(
    conn: psycopg.Connection, limit: int, recheck: bool = False
) -> tuple[dict[str, int], list[int]]:
    """A még nem keresett (recheck esetén az összes) személy Wikipédia-szócikkének megkeresése, a legtöbb
    cikkben szereplő elöl. Visszaadja: (darabszám wiki_status szerint + "error", az új person-wiki linkek)."""
    rows = conn.execute(
        """
        SELECT p.id FROM persons p
        WHERE %(recheck)s OR p.wiki_checked_at IS NULL
        ORDER BY (SELECT count(*) FROM article_persons ap WHERE ap.person_id = p.id) DESC, p.id
        LIMIT %(limit)s
        """,
        {"recheck": recheck, "limit": limit},
    ).fetchall()
    conn.commit()  # személyenként véglegesítünk, így egy megszakított futás eredménye is megmarad
    counts = {"found": 0, "not_found": 0, "disambiguation": 0, "not_person": 0, "error": 0}
    new_links: list[int] = []
    for (person_id,) in rows:
        try:
            status, link_id = link_person_wikipedia(conn, person_id)
            conn.commit()
        except Exception as exc:
            conn.rollback()
            counts["error"] += 1
            log.warning("HIBA  Wikipédia, személy %s: %s", person_id, exc)
            continue
        counts[status] += 1
        if link_id:
            new_links.append(link_id)
    return counts, new_links
