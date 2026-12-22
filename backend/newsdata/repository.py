"""Adatbázis-műveletek."""

import logging
import shutil
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from .config import DATABASE_URL, HTML_DIR, MAX_ATTEMPTS, PROJECT_ROOT
from .feeds import fetch_feed
from .scraper import domain_host, save_html, slugify, validate_url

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
    (data/html/<slug>). Visszaadja a törölt linkek számát."""
    with conn.transaction():
        row = conn.execute("SELECT slug FROM domains WHERE id = %s FOR UPDATE", (domain_id,)).fetchone()
        if not row:
            raise LookupError(f"Ismeretlen domain: {domain_id}")
        slug = row[0]
        deleted = conn.execute("DELETE FROM links WHERE domain_id = %s", (domain_id,)).rowcount
        conn.execute("DELETE FROM domains WHERE id = %s", (domain_id,))  # a feeds ON DELETE CASCADE

    folder = (HTML_DIR / slug).resolve()
    if slug and folder.parent == HTML_DIR.resolve() and folder.is_dir():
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
            count(l.id) FILTER (WHERE {STATUS_FILTERS['failed']}) AS failed
        FROM domains d
        LEFT JOIN links l ON l.domain_id = d.id
        {where}
        GROUP BY d.id
        ORDER BY d.host
        """,
        {"host": host, "max": MAX_ATTEMPTS},
    ).fetchall()


# --- Linkek ------------------------------------------------------------------


def ensure_link(conn: psycopg.Connection, url: str) -> tuple[int, str, bool]:
    """Felveszi a linket (és szükség esetén a domainjét). Visszaadja: (link id, domain slug, új-e)."""
    domain_id, slug, _ = get_or_create_domain(conn, domain_host(url))
    row = conn.execute(
        "INSERT INTO links (domain_id, url) VALUES (%s, %s) ON CONFLICT (url) DO NOTHING RETURNING id",
        (domain_id, url),
    ).fetchone()
    if row:
        return row[0], slug, True
    row = conn.execute("SELECT id FROM links WHERE url = %s", (url,)).fetchone()
    return row[0], slug, False


def list_links(
    conn: psycopg.Connection, domain_id: int, status: str | None, limit: int, offset: int
) -> tuple[list[dict], int]:
    """Egy domain linkjei, legújabb elöl. Visszaadja: (linkek, összes darabszám a szűrés után)."""
    where = "l.domain_id = %(domain_id)s"
    if status:
        where += f" AND {STATUS_FILTERS[status]}"
    params = {"domain_id": domain_id, "max": MAX_ATTEMPTS, "limit": limit, "offset": offset}
    cur = conn.cursor(row_factory=dict_row)
    total = cur.execute(f"SELECT count(*) AS n FROM links l WHERE {where}", params).fetchone()["n"]
    rows = cur.execute(
        f"""
        SELECT l.id, l.url, l.file_path, l.downloaded_at, l.attempts, l.last_error, l.created_at,
               {LINK_STATUS_SQL} AS status
        FROM links l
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
    """Letölti a linket, és rögzíti az eredményt. Siker esetén a fájl útvonalát adja vissza."""
    try:
        target = save_html(url, domain_slug)
    except Exception as exc:
        mark_failed(conn, link_id, str(exc))
        log.warning("HIBA  %s: %s", url, exc)
        return None
    mark_downloaded(conn, link_id, target)
    log.info("OK    %s -> %s", url, target)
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
                link_id, _, is_new = ensure_link(conn, validate_url(link))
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
