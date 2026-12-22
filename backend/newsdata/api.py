"""HTTP API a newsdata adatbázishoz.

Indítás (a backend mappából): uvicorn newsdata.api:app --reload
"""

import logging
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, Field

from . import repository as repo
from .config import CORS_ORIGINS
from .nlp import NlpError
from .parsers import LinkType, ParseError, registered_parsers
from .scraper import normalize_host, validate_url
from .search import SearchError
from .wikipedia import WikiError

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")



@asynccontextmanager
async def lifespan(_: FastAPI):
    with repo.connect() as conn:
        repo.ensure_schema(conn)
    yield


app = FastAPI(title="newsdata API", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_methods=["*"], allow_headers=["*"])
api = APIRouter(prefix="/api")

MAX_URLS_PER_REQUEST = 1000


# --- Sémák -------------------------------------------------------------------


class DomainStats(BaseModel):
    id: int
    domain: str
    slug: str
    created_at: datetime
    total: int
    downloaded: int
    pending: int  # még letöltésre vár
    failed: int  # MAX_ATTEMPTS-szer sikertelen, nem próbáljuk újra
    articles: int  # feldolgozott cikkek


class DomainCreate(BaseModel):
    host: str = Field(description='Pl. "index.hu", "www.index.hu" vagy "https://index.hu/"')


class DomainCreated(DomainStats):
    created: bool


class Link(BaseModel):
    id: int
    url: str
    type: LinkType
    article_id: int | None  # a feldolgozott cikk, ha van
    status: Literal["downloaded", "pending", "failed"]
    file_path: str | None
    downloaded_at: datetime | None
    attempts: int
    last_error: str | None
    created_at: datetime


class LinkPage(BaseModel):
    items: list[Link]
    total: int
    limit: int
    offset: int


class LinksCreate(BaseModel):
    urls: list[str] = Field(max_length=MAX_URLS_PER_REQUEST)
    download: bool = Field(False, description="Az új linkek letöltése azonnal, a háttérben")
    type: LinkType | None = Field(None, description="Az új linkek típusa; ha nincs megadva, a domain parsere dönti el")


class LinkResult(BaseModel):
    url: str
    status: Literal["added", "existing", "invalid"]
    type: LinkType | None = None
    domain: str | None = None
    error: str | None = None


class LinksCreated(BaseModel):
    added: int
    existing: int
    invalid: int
    results: list[LinkResult]
    download_started: bool


class Feed(BaseModel):
    id: int
    domain: str
    url: str
    title: str | None
    last_fetched_at: datetime | None
    last_item_count: int | None
    last_added: int | None
    last_error: str | None
    created_at: datetime


class FeedCreate(BaseModel):
    url: str = Field(description="Az RSS/Atom csatorna URL-je")


class FeedCreated(Feed):
    created: bool


class FeedImport(BaseModel):
    id: int
    url: str
    found: int  # ennyi link volt a csatornában
    added: int
    existing: int
    invalid: int
    error: str | None


class FeedImports(BaseModel):
    feeds: list[FeedImport]
    added: int
    download_started: bool


class ImageFace(BaseModel):
    id: int  # az arckép: GET /api/faces/{id}.jpg
    x: int
    y: int
    width: int
    height: int
    score: float


class ArticleImage(BaseModel):
    id: int
    url: str
    caption: str | None
    alt: str | None
    is_main: bool
    has_face: bool | None  # None: még nem vizsgáltuk, vagy a vizsgálat hibára futott (face_error)
    faces_checked_at: datetime | None
    face_error: str | None
    faces: list[ImageFace]


class ArticleSummary(BaseModel):
    id: int
    link_id: int
    domain: str
    url: str
    title: str
    lead: str | None
    authors: list[str]
    published_at: datetime | None
    section: str | None
    image_url: str | None  # az első (fő) kép
    image_count: int
    parser: str
    parsed_at: datetime


class NlpEntity(BaseModel):
    text: str
    lemma: str  # szótári alak (Belgrádtól -> Belgrád)
    label: str  # PER, LOC, ORG, MISC
    start: int  # karakterpozíció a cikk szövegében (GET /api/articles/{id}/text)
    end: int
    start_token: int
    end_token: int


NlpStatus = Literal["done", "skipped", "error"]


class ArticlePerson(BaseModel):
    id: int
    name: str
    wikipedia_url: str | None
    mentions: int  # ennyiszer említi a cikk


WikiStatus = Literal["found", "not_found", "disambiguation", "not_person"]


class Person(BaseModel):
    id: int
    name: str
    wikipedia_url: str | None
    wiki_status: WikiStatus | None  # None: még nem kerestük a Wikipédián (make wiki)
    wiki_checked_at: datetime | None
    image_id: int | None  # a személy képe: GET /api/person-images/{id}
    created_at: datetime
    article_count: int
    mention_count: int


class PersonPage(BaseModel):
    items: list[Person]
    total: int
    limit: int
    offset: int


class PersonUpdate(BaseModel):
    wikipedia_url: str | None = Field(description="A személy Wikipédia-szócikke; null vagy üres: törlés")


class PersonWikiResult(BaseModel):
    found: int
    not_found: int
    disambiguation: int
    not_person: int
    error: int
    new_links: list[int]  # az új person-wiki linkek


class PersonExtractResult(BaseModel):
    articles: int  # feldolgozott cikkek
    persons: int  # cikk–személy kapcsolatok
    created: int  # új személyek


class Article(ArticleSummary):
    content: str | None
    modified_at: datetime | None
    tags: list[str]
    language: str | None
    images: list[ArticleImage]
    nlp_status: NlpStatus | None  # None: még nem elemeztük; skipped: nem magyar nyelvű
    nlp_at: datetime | None
    nlp_error: str | None
    nlp_model: str | None
    sentence_count: int | None
    word_count: int | None  # írásjelek nélkül
    entities: list[NlpEntity]
    persons: list[ArticlePerson]


class NlpToken(BaseModel):
    i: int  # sorszám a dokumentumban (a szóköz/sortörés tokenek kimaradnak)
    text: str
    start: int  # karakterpozíció a szövegben
    lemma: str
    pos: str  # UD szófaj
    tag: str
    morph: str  # pl. Case=Ine|Number=Sing
    dep: str  # függőségi viszony
    head: int  # a fej token sorszáma (i)
    sent: int | None  # a mondat sorszáma
    is_stop: bool
    ent: str | None  # az entitás típusa, ha a token egy entitás része


class NlpSentence(BaseModel):
    start: int
    end: int


class NlpResult(BaseModel):
    model: str
    sentences: list[NlpSentence]
    tokens: list[NlpToken]
    entities: list[NlpEntity]


class ArticleNlp(BaseModel):
    id: int
    language: str | None
    text: str  # az elemzett szöveg: cím, lead, törzs, üres sorral elválasztva
    nlp_status: NlpStatus | None
    nlp_at: datetime | None
    nlp_error: str | None
    nlp: NlpResult | None


class NlpRunResult(BaseModel):
    analyzed: int
    skipped: int  # nem magyar nyelvű
    failed: int


class ArticlePage(BaseModel):
    items: list[ArticleSummary]
    total: int
    limit: int
    offset: int


class ArticleSearchHit(ArticleSummary):
    score: float  # Elasticsearch relevancia
    highlight: dict[str, list[str]]  # mezőnként a találatot tartalmazó részletek, <mark> jelöléssel (HTML)


class ArticleSearchPage(BaseModel):
    items: list[ArticleSearchHit]
    total: int
    limit: int
    offset: int


class SimilarArticle(ArticleSummary):
    score: float  # az Elasticsearch more_like_this pontszáma (nem normált)


class ImageListItem(BaseModel):
    id: int
    url: str
    caption: str | None
    alt: str | None
    is_main: bool
    has_face: bool | None
    faces_checked_at: datetime | None
    face_error: str | None
    face_ids: list[int]  # az arcképek: GET /api/faces/{id}.jpg, a magabiztosabb elöl
    article_id: int
    article_title: str
    published_at: datetime | None
    domain: str


class ImagePage(BaseModel):
    items: list[ImageListItem]
    total: int
    limit: int
    offset: int


class FaceDetectResult(BaseModel):
    with_face: int  # képek, amelyeken van arc
    without_face: int
    failed: int


class ParseResult(BaseModel):
    parsed: int  # cikként feldolgozva
    skipped: int  # nem cikk
    failed: int


# --- Segédfüggvények ---------------------------------------------------------


def parse_host(domain: str) -> str:
    try:
        return normalize_host(domain)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def get_domain_stats(conn, host: str) -> dict:
    rows = repo.domain_stats(conn, host)
    if not rows:
        raise HTTPException(status_code=404, detail=f"Ismeretlen domain: {host}")
    return rows[0]


def download_in_background(link_ids: list[int]) -> None:
    with repo.connect() as conn:
        ok, failed = repo.download_pending(conn, len(link_ids), only_ids=link_ids)
    logging.getLogger(__name__).info("Háttérletöltés kész: %d sikeres, %d sikertelen", ok, failed)


def require_domain(conn, domain: str) -> int:
    host = parse_host(domain)
    found = repo.find_domain(conn, host)
    if not found:
        raise HTTPException(status_code=404, detail=f"Ismeretlen domain: {host}")
    return found[0]


def import_feeds(results: list[dict], download: bool, background: BackgroundTasks) -> dict:
    new_ids = [i for r in results for i in r["new_ids"]]
    download_started = download and bool(new_ids)
    if download_started:
        background.add_task(download_in_background, new_ids)
    return {"feeds": results, "added": len(new_ids), "download_started": download_started}


# --- Végpontok ---------------------------------------------------------------


@api.get("/domains", response_model=list[DomainStats])
def list_domains() -> list[dict]:
    """Az összes domain, linkszámokkal."""
    with repo.connect() as conn:
        return repo.domain_stats(conn)


@api.post("/domains", response_model=DomainCreated, status_code=201)
def create_domain(body: DomainCreate) -> dict:
    """Új domain felvétele. Ha már létezik, a meglévőt adja vissza (created=false)."""
    host = parse_host(body.host)
    with repo.connect() as conn:
        _, _, created = repo.get_or_create_domain(conn, host)
        return {**get_domain_stats(conn, host), "created": created}


@api.get("/domains/{domain}", response_model=DomainStats)
def get_domain(domain: str) -> dict:
    with repo.connect() as conn:
        return get_domain_stats(conn, parse_host(domain))


@api.delete("/domains/{domain}", status_code=204)
def delete_domain(domain: str) -> None:
    """Domain törlése a linkjeivel, csatornáival és a letöltött HTML fájljaival együtt."""
    with repo.connect() as conn:
        repo.delete_domain(conn, require_domain(conn, domain))


@api.get("/domains/{domain}/links/count", response_model=DomainStats)
def domain_link_count(domain: str) -> dict:
    """Visszaadja, hány link tartozik a domainhez, letöltési állapot szerint bontva."""
    return get_domain(domain)


@api.get("/domains/{domain}/links", response_model=LinkPage)
def domain_links(
    domain: str,
    status: Literal["downloaded", "pending", "failed"] | None = None,
    type: LinkType | None = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> dict:
    """A domain linkjei, legújabb elöl, opcionálisan állapot és típus szerint szűrve."""
    with repo.connect() as conn:
        items, total = repo.list_links(conn, require_domain(conn, domain), status, limit, offset, type)
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@api.post("/links", response_model=LinksCreated)
def create_links(body: LinksCreate, background: BackgroundTasks) -> dict:
    """Linkek felvétele letöltendőként. Az ismeretlen domainek automatikusan létrejönnek."""
    results: list[dict] = []
    new_ids: list[int] = []
    seen: set[str] = set()

    with repo.connect() as conn:
        for raw in body.urls:
            raw = raw.strip()
            if not raw or raw in seen:
                continue
            seen.add(raw)
            try:
                url = validate_url(raw)
                link_type = body.type or repo.classify_link(url)
                link_id, _, is_new = repo.ensure_link(conn, url, link_type)
            except ValueError as exc:
                results.append({"url": raw, "status": "invalid", "error": str(exc)})
                continue
            if is_new:
                new_ids.append(link_id)
            results.append(
                {
                    "url": url,
                    "status": "added" if is_new else "existing",
                    "domain": normalize_host(url),
                    "type": link_type if is_new else None,
                }
            )

    download_started = body.download and bool(new_ids)
    if download_started:
        background.add_task(download_in_background, new_ids)

    counts = {s: sum(r["status"] == s for r in results) for s in ("added", "existing", "invalid")}
    return {**counts, "results": results, "download_started": download_started}


# --- RSS csatornák ---


@api.get("/feeds", response_model=list[Feed])
def list_feeds() -> list[dict]:
    """Az összes regisztrált csatorna."""
    with repo.connect() as conn:
        return repo.list_feeds(conn)


@api.get("/domains/{domain}/feeds", response_model=list[Feed])
def domain_feeds(domain: str) -> list[dict]:
    """A domainhez regisztrált csatornák."""
    with repo.connect() as conn:
        return repo.list_feeds(conn, require_domain(conn, domain))


@api.post("/domains/{domain}/feeds", response_model=FeedCreated, status_code=201)
def create_feed(domain: str, body: FeedCreate) -> dict:
    """Csatorna regisztrálása a domainhez. Ha az URL már szerepel, a meglévőt adja vissza (created=false)."""
    with repo.connect() as conn:
        domain_id = require_domain(conn, domain)
        try:
            feed_id, created = repo.add_feed(conn, domain_id, body.url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {**repo.get_feed(conn, feed_id), "created": created}


@api.delete("/feeds/{feed_id}", status_code=204)
def delete_feed(feed_id: int) -> None:
    """Csatorna törlése. A belőle már felvett linkek megmaradnak."""
    with repo.connect() as conn:
        if not repo.delete_feed(conn, feed_id):
            raise HTTPException(status_code=404, detail=f"Ismeretlen csatorna: {feed_id}")


@api.post("/feeds/fetch", response_model=FeedImports)
def fetch_all_feeds(background: BackgroundTasks, download: bool = False) -> dict:
    """Az összes csatorna lekérése, az új linkek felvétele (download=true esetén letöltése is)."""
    with repo.connect() as conn:
        results = repo.import_all_feeds(conn)
    return import_feeds(results, download, background)


@api.post("/domains/{domain}/feeds/fetch", response_model=FeedImports)
def fetch_domain_feeds(domain: str, background: BackgroundTasks, download: bool = False) -> dict:
    """A domain összes csatornájának lekérése."""
    with repo.connect() as conn:
        results = repo.import_all_feeds(conn, require_domain(conn, domain))
    return import_feeds(results, download, background)


@api.post("/feeds/{feed_id}/fetch", response_model=FeedImports)
def fetch_feed(feed_id: int, background: BackgroundTasks, download: bool = False) -> dict:
    """Egy csatorna lekérése, az új linkek felvétele (download=true esetén letöltése is)."""
    with repo.connect() as conn:
        feed = repo.get_feed(conn, feed_id)
        if not feed:
            raise HTTPException(status_code=404, detail=f"Ismeretlen csatorna: {feed_id}")
        result = {"id": feed_id, "url": feed["url"], **repo.import_feed(conn, feed_id)}
    return import_feeds([result], download, background)


# --- Cikkek ---


@api.get("/parsers", response_model=dict[str, str])
def list_parsers() -> dict:
    """A domainekhez regisztrált parserek (host -> osztálynév). A többi domainre a GenericParser vonatkozik."""
    return registered_parsers()


@api.get("/articles", response_model=ArticlePage)
def list_articles(
    domain: str | None = None,
    q: str | None = Query(None, description="Keresés a címben és a leadben"),
    person: int | None = Query(None, description="Csak az ezt a személyt (id) említő cikkek"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> dict:
    """A feldolgozott cikkek, a legfrissebb megjelenésű elöl, opcionálisan domainre, szövegre és személyre szűrve."""
    with repo.connect() as conn:
        domain_id = require_domain(conn, domain) if domain else None
        items, total = repo.list_articles(conn, limit, offset, domain_id, (q or "").strip() or None, person)
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@api.get("/articles/search", response_model=ArticleSearchPage)
def search_articles(
    q: str = Query(..., min_length=1, description="Keresés a címben, a leadben és a szövegben (Elasticsearch)"),
    domain: str | None = None,
    limit: int = Query(20, ge=1, le=200),
    offset: int = Query(0, ge=0, le=10000),
) -> dict:
    """Szabad szavas keresés a cikkekben, a legrelevánsabb elöl. Csak az indexelt cikkekben (make index)."""
    with repo.connect() as conn:
        host = parse_host(domain) if domain else None
        try:
            items, total = repo.search_articles(conn, q.strip(), limit, offset, host)
        except SearchError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@api.get("/articles/{article_id}/similar", response_model=list[SimilarArticle])
def similar_articles(article_id: int, limit: int = Query(20, ge=1, le=100)) -> list[dict]:
    """A cikkhez hasonló cikkek (± egy héten belül megjelentek) az article_similarities táblából (make similar)."""
    with repo.connect() as conn:
        return repo.similar_articles(conn, article_id, limit)


@api.post("/articles/{article_id}/similar", response_model=list[SimilarArticle])
def find_similar_articles(article_id: int, limit: int = Query(20, ge=1, le=100)) -> list[dict]:
    """A cikk (újra)indexelése, ha szükséges, és a hasonló cikkeinek újbóli megkeresése."""
    with repo.connect() as conn:
        try:
            repo.refresh_article_similarities(conn, article_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except SearchError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return repo.similar_articles(conn, article_id, limit)


@api.get("/domains/{domain}/articles", response_model=ArticlePage)
def domain_articles(
    domain: str, limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0)
) -> dict:
    """A domain feldolgozott cikkei, a legfrissebb megjelenésű elöl."""
    return list_articles(domain=domain, q=None, person=None, limit=limit, offset=offset)


@api.post("/domains/{domain}/articles/parse", response_model=ParseResult)
def parse_domain_articles(
    domain: str, limit: int = Query(500, ge=1, le=5000), reparse: bool = False
) -> dict:
    """A domain letöltött, még fel nem dolgozott (reparse=true esetén az összes) cikkének feldolgozása."""
    with repo.connect() as conn:
        parsed, skipped, failed = repo.parse_pending(conn, limit, require_domain(conn, domain), reparse)
    return {"parsed": parsed, "skipped": skipped, "failed": failed}


@api.get("/articles/{article_id}", response_model=Article)
def get_article(article_id: int) -> dict:
    """Egy cikk teljes szöveggel és a képeivel."""
    with repo.connect() as conn:
        article = repo.get_article(conn, article_id)
    if not article:
        raise HTTPException(status_code=404, detail=f"Ismeretlen cikk: {article_id}")
    return article


@api.post("/links/{link_id}/parse", response_model=Article)
def parse_link(link_id: int) -> dict:
    """Egy letöltött link (újra)feldolgozása a domain parserével."""
    with repo.connect() as conn:
        try:
            article_id = repo.parse_link(conn, link_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ParseError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if article_id is None:
            raise HTTPException(status_code=422, detail="A link nem cikk (típusa vagy a tartalma alapján)")
        return repo.get_article(conn, article_id)


@api.get("/images", response_model=ImagePage)
def list_images(
    domain: str | None = None,
    q: str | None = Query(None, description="Keresés a képaláírásban, az alt szövegben és a cikk címében"),
    face: Literal["yes", "no", "unchecked", "error"] | None = Query(
        None, description="yes: van rajta arc, no: nincs, unchecked: még nem vizsgált, error: a vizsgálat hibás"
    ),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> dict:
    """A cikkek képei, a legfrissebb cikkéi elöl."""
    with repo.connect() as conn:
        domain_id = require_domain(conn, domain) if domain else None
        items, total = repo.list_images(conn, limit, offset, domain_id, (q or "").strip() or None, face)
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@api.post("/articles/{article_id}/faces", response_model=Article)
def detect_article_faces(article_id: int) -> dict:
    """A cikk összes képének (újbóli) arcfelismerése."""
    with repo.connect() as conn:
        article = repo.get_article(conn, article_id)
        if not article:
            raise HTTPException(status_code=404, detail=f"Ismeretlen cikk: {article_id}")
        for image in article["images"]:
            with conn.transaction():
                repo.detect_image_faces(conn, image["id"])
        return repo.get_article(conn, article_id)


@api.post("/domains/{domain}/faces", response_model=FaceDetectResult)
def detect_domain_faces(domain: str, limit: int = Query(200, ge=1, le=5000), recheck: bool = False) -> dict:
    """A domain még nem vizsgált (recheck=true esetén az összes) képének arcfelismerése."""
    with repo.connect() as conn:
        with_face, without_face, failed = repo.detect_pending_faces(conn, limit, require_domain(conn, domain), recheck)
    return {"with_face": with_face, "without_face": without_face, "failed": failed}


@api.get("/articles/{article_id}/text", response_class=PlainTextResponse)
def article_text(article_id: int) -> str:
    """A cikk sima szövege: cím, lead és törzs, üres sorral elválasztva."""
    with repo.connect() as conn:
        text = repo.article_text(conn, article_id)
    if text is None:
        raise HTTPException(status_code=404, detail=f"Ismeretlen cikk: {article_id}")
    return text


@api.get("/articles/{article_id}/nlp", response_model=ArticleNlp)
def get_article_nlp(article_id: int) -> dict:
    """A cikk szövege és a nyelvi elemzés teljes eredménye (mondatok, tokenek, entitások)."""
    with repo.connect() as conn:
        result = repo.article_nlp(conn, article_id)
    if not result:
        raise HTTPException(status_code=404, detail=f"Ismeretlen cikk: {article_id}")
    return result


@api.post("/articles/{article_id}/nlp", response_model=Article)
def analyze_article(article_id: int) -> dict:
    """A cikk (újbóli) nyelvi elemzése a HuSpaCy-vel, ha magyar nyelvű."""
    with repo.connect() as conn:
        try:
            repo.analyze_article(conn, article_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except NlpError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return repo.get_article(conn, article_id)


@api.post("/domains/{domain}/nlp", response_model=NlpRunResult)
def analyze_domain_articles(domain: str, limit: int = Query(200, ge=1, le=5000), reanalyze: bool = False) -> dict:
    """A domain még nem elemzett (reanalyze=true esetén az összes) cikkének nyelvi elemzése."""
    with repo.connect() as conn:
        try:
            analyzed, skipped, failed = repo.analyze_pending(conn, limit, require_domain(conn, domain), reanalyze)
        except NlpError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"analyzed": analyzed, "skipped": skipped, "failed": failed}


# --- Személyek ---


def validate_wikipedia_url(url: str | None) -> str | None:
    url = (url or "").strip()
    if not url:
        return None
    try:
        url = validate_url(url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not normalize_host(url).endswith("wikipedia.org"):
        raise HTTPException(status_code=400, detail="Nem Wikipédia link (*.wikipedia.org)")
    return url


@api.get("/persons", response_model=PersonPage)
def list_persons(
    q: str | None = Query(None, description="Keresés a névben"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> dict:
    """A cikkekben említett személyek, a legtöbb cikkben szereplő elöl."""
    with repo.connect() as conn:
        items, total = repo.list_persons(conn, limit, offset, (q or "").strip() or None)
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@api.post("/persons/extract", response_model=PersonExtractResult)
def extract_persons(limit: int = Query(5000, ge=1, le=100000), rebuild: bool = False) -> dict:
    """A még fel nem dolgozott (rebuild=true esetén az összes) elemzett cikk személyeinek felvétele."""
    with repo.connect() as conn:
        articles, persons, created = repo.extract_pending_persons(conn, limit, None, rebuild)
    return {"articles": articles, "persons": persons, "created": created}


@api.post("/persons/wiki", response_model=PersonWikiResult)
def link_persons_wikipedia(limit: int = Query(100, ge=1, le=10000), recheck: bool = False) -> dict:
    """A még nem keresett (recheck=true esetén az összes) személy Wikipédia-szócikkének megkeresése (lásd
    POST /persons/{id}/wiki), a legtöbb cikkben szereplő elöl."""
    with repo.connect() as conn:
        counts, new_links = repo.link_pending_persons(conn, limit, recheck)
    return {**counts, "new_links": new_links}


@api.post("/persons/{person_id}/wiki", response_model=Person)
def link_person_wikipedia(person_id: int) -> dict:
    """A személy Wikipédia-szócikkének megkeresése (a neve, vagy a megadott link alapján). Találat esetén
    kitölti a linkjét, a szócikket person-wiki linkként felveszi letöltendőként, és lementi a képét."""
    with repo.connect() as conn:
        try:
            repo.link_person_wikipedia(conn, person_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except WikiError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return repo.get_person(conn, person_id)


@api.get("/persons/{person_id}", response_model=Person)
def get_person(person_id: int) -> dict:
    """Egy személy; a cikkei: GET /api/articles?person={id}."""
    with repo.connect() as conn:
        person = repo.get_person(conn, person_id)
    if not person:
        raise HTTPException(status_code=404, detail=f"Ismeretlen személy: {person_id}")
    return person


@api.patch("/persons/{person_id}", response_model=Person)
def update_person(person_id: int, body: PersonUpdate) -> dict:
    """A személy Wikipédia linkjének beállítása vagy törlése."""
    url = validate_wikipedia_url(body.wikipedia_url)
    with repo.connect() as conn:
        if not repo.update_person(conn, person_id, url):
            raise HTTPException(status_code=404, detail=f"Ismeretlen személy: {person_id}")
        return repo.get_person(conn, person_id)


@api.get("/person-images/{image_id}", response_class=FileResponse)
def person_image(image_id: int) -> FileResponse:
    """Egy személy lementett képe."""
    with repo.connect() as conn:
        path = repo.person_image_file(conn, image_id)
    if not path or not path.is_file():
        raise HTTPException(status_code=404, detail=f"Ismeretlen kép: {image_id}")
    return FileResponse(path)


@api.get("/faces/{face_id}.jpg", response_class=FileResponse)
def face_image(face_id: int) -> FileResponse:
    """Egy kivágott arckép."""
    with repo.connect() as conn:
        path = repo.face_file(conn, face_id)
    if not path or not path.is_file():
        raise HTTPException(status_code=404, detail=f"Ismeretlen arckép: {face_id}")
    return FileResponse(path, media_type="image/jpeg")


app.include_router(api)
