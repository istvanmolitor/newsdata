"""A parserek közös őse és a közös DTO-k.

Egy domain parsere a BaseParser leszármazottja, a `domains` attribútumban sorolja fel a hostokat,
amelyekre vonatkozik. A BaseParser metaadatokból (JSON-LD, OpenGraph, <meta>) mindent kiolvas, amit
tud; a leszármazottak CSS szelektorokkal (content_selector, lead_selector, ...) vagy az extract_*
metódusok felülírásával finomítják ezt.
"""

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import ClassVar, Literal, get_args
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, Tag

LinkType = Literal["article", "page", "rss", "sitemap", "robotstxt", "person-wiki"]
LINK_TYPES: tuple[str, ...] = get_args(LinkType)

# JSON-LD típusok, amelyek cikket jelölnek
ARTICLE_LD_TYPES = {
    "Article",
    "NewsArticle",
    "ReportageNewsArticle",
    "AnalysisNewsArticle",
    "OpinionNewsArticle",
    "BackgroundNewsArticle",
    "ReviewNewsArticle",
    "BlogPosting",
    "LiveBlogPosting",
}

# Ezek a cikktörzsben szöveges blokknak számítanak
TEXT_BLOCKS = ["p", "h2", "h3", "h4", "h5", "h6", "li", "blockquote"]

RSS_PATH_RE = re.compile(r"(^|/)(rss|feed|atom)(/|\.xml)?$|\.(rss|atom)$|(^|/)rss\.xml$", re.IGNORECASE)
SITEMAP_PATH_RE = re.compile(r"sitemap.*\.xml(\.gz)?$", re.IGNORECASE)
# /rovat/2026/12/22/cim vagy /rovat/alrovat/2026/12/22/cim
DATED_ARTICLE_RE = re.compile(r"^/(?:[\w-]+/){1,3}\d{4}/\d{2}/\d{2}/[\w-]+/?$")


class ParseError(ValueError):
    """A HTML-ből nem állítható elő cikk."""


@dataclass
class ImageDTO:
    url: str
    caption: str | None = None
    alt: str | None = None
    is_main: bool = False  # a cikk fő (borító) képe


@dataclass
class ArticleDTO:
    url: str
    title: str
    lead: str | None = None
    content: str | None = None  # sima szöveg, a bekezdések között üres sor
    authors: list[str] = field(default_factory=list)
    published_at: datetime | None = None
    modified_at: datetime | None = None
    section: str | None = None
    tags: list[str] = field(default_factory=list)
    language: str | None = None
    images: list[ImageDTO] = field(default_factory=list)


class BaseParser:
    """Minden domain parserének közös őse."""

    # A hostok (domains.host alakban), amelyekre a parser vonatkozik. Üres: nem regisztrálódik.
    domains: ClassVar[tuple[str, ...]] = ()

    # A cikk URL-jére illő minták (az URL path részére); ha illeszkedik, a link típusa "article"
    article_url_patterns: ClassVar[tuple[re.Pattern, ...]] = (DATED_ARTICLE_RE,)

    # CSS szelektorok; az első találat számít
    title_selector: ClassVar[str | None] = None
    lead_selector: ClassVar[str | None] = None
    content_selector: ClassVar[str | None] = None
    main_image_selector: ClassVar[str | None] = None
    # A cikktörzsből ezeket (hirdetés, ajánló, beágyazás) figyelmen kívül hagyjuk
    content_exclude: ClassVar[tuple[str, ...]] = ("script", "style", "noscript", "iframe", "aside", "form")

    @property
    def name(self) -> str:
        return type(self).__name__

    # --- Link típus --------------------------------------------------------------

    def link_type(self, url: str) -> LinkType:
        """A link típusa az URL alapján."""
        path = urlparse(url).path or "/"
        if path.lower() == "/robots.txt":
            return "robotstxt"
        if SITEMAP_PATH_RE.search(path):
            return "sitemap"
        if RSS_PATH_RE.search(path.rstrip("/") or "/"):
            return "rss"
        if any(p.search(path) for p in self.article_url_patterns):
            return "article"
        return "page"

    def is_article_html(self, soup: BeautifulSoup) -> bool:
        """A letöltött oldal cikk-e (og:type=article vagy cikk típusú JSON-LD)."""
        if (self.meta(soup, "og:type") or "").lower() == "article":
            return True
        return self.article_ld(soup) is not None

    # --- Feldolgozás -------------------------------------------------------------

    def soup(self, html: str) -> BeautifulSoup:
        return BeautifulSoup(html, "html.parser")

    def parse_article(self, html: str, url: str) -> ArticleDTO:
        """A cikk HTML-jéből ArticleDTO-t készít. ParseError, ha nem található benne cikk."""
        soup = self.soup(html)
        ld = self.article_ld(soup) or {}
        title = self.extract_title(soup, ld)
        if not title:
            raise ParseError(f"Nem található a cikk címe: {url}")
        return ArticleDTO(
            url=url,
            title=title,
            lead=self.extract_lead(soup, ld),
            content=self.extract_content(soup, ld),
            authors=self.extract_authors(soup, ld),
            published_at=self.extract_published_at(soup, ld),
            modified_at=self.extract_modified_at(soup, ld),
            section=self.extract_section(soup, ld),
            tags=self.extract_tags(soup, ld),
            language=self.extract_language(soup, ld),
            images=self.extract_images(soup, ld, url),
        )

    # --- Mezők (a leszármazottak felülírhatják) ------------------------------------

    def extract_title(self, soup: BeautifulSoup, ld: dict) -> str | None:
        return first_text(
            self.select_text(soup, self.title_selector),
            self.meta(soup, "og:title"),
            ld.get("headline"),
            self.select_text(soup, "h1"),
            soup.title.get_text() if soup.title else None,
        )

    def extract_lead(self, soup: BeautifulSoup, ld: dict) -> str | None:
        return first_text(
            self.select_text(soup, self.lead_selector),
            self.meta(soup, "og:description"),
            ld.get("description"),
            self.meta(soup, "description"),
        )

    def extract_content(self, soup: BeautifulSoup, ld: dict) -> str | None:
        container = self.content_container(soup)
        if container is None:
            return clean(ld.get("articleBody"))
        return text_blocks(container, self.content_exclude) or None

    def content_container(self, soup: BeautifulSoup) -> Tag | None:
        selectors = [self.content_selector] if self.content_selector else []
        selectors += ['[itemprop="articleBody"]', "article"]
        for selector in selectors:
            found = soup.select_one(selector)
            if found is not None:
                return found
        return None

    def extract_authors(self, soup: BeautifulSoup, ld: dict) -> list[str]:
        names = [clean(a.get("name")) if isinstance(a, dict) else clean(a) for a in as_list(ld.get("author"))]
        names = [n for n in names if n]
        if not names:
            # az article:author gyakran URL (pl. /szerzo/...), azt kihagyjuk
            candidates = self.meta_all(soup, "author") + self.meta_all(soup, "article:author")
            names = [n for n in candidates if not n.startswith(("/", "http://", "https://"))]
        return unique(names)

    def extract_published_at(self, soup: BeautifulSoup, ld: dict) -> datetime | None:
        return parse_datetime(self.meta(soup, "article:published_time") or ld.get("datePublished"))

    def extract_modified_at(self, soup: BeautifulSoup, ld: dict) -> datetime | None:
        return parse_datetime(
            self.meta(soup, "article:modified_time") or self.meta(soup, "og:updated_time") or ld.get("dateModified")
        )

    def extract_section(self, soup: BeautifulSoup, ld: dict) -> str | None:
        return first_text(self.meta(soup, "article:section"), *as_list(ld.get("articleSection"))[:1])

    def extract_tags(self, soup: BeautifulSoup, ld: dict) -> list[str]:
        tags = self.meta_all(soup, "article:tag")
        if not tags:
            keywords = self.meta(soup, "keywords") or ld.get("keywords") or ""
            if isinstance(keywords, list):
                keywords = ",".join(map(str, keywords))
            tags = [clean(k) for k in keywords.split(",")]
        return unique(t for t in tags if t)

    def extract_language(self, soup: BeautifulSoup, ld: dict) -> str | None:
        html = soup.find("html")
        lang = html.get("lang") if html else None
        return clean(lang or ld.get("inLanguage") or self.meta(soup, "og:locale"))

    def extract_images(self, soup: BeautifulSoup, ld: dict, url: str) -> list[ImageDTO]:
        """A fő kép (main_image_selector, og:image vagy JSON-LD image), utána a cikktörzs képei."""
        images: list[ImageDTO] = []

        main = None
        if self.main_image_selector and (el := soup.select_one(self.main_image_selector)):
            main = image_from_img(el, url)
        if main is None:
            ld_image = as_list(ld.get("image"))[:1]
            ld_url = ld_image[0].get("url") if ld_image and isinstance(ld_image[0], dict) else (ld_image or [None])[0]
            src = self.meta(soup, "og:image") or ld_url
            if src:
                main = ImageDTO(url=urljoin(url, src))
        if main:
            main.is_main = True
            images.append(main)

        container = self.content_container(soup)
        if container is not None:
            for img in container.find_all("img"):
                if excluded(img, container, self.content_exclude):
                    continue
                image = image_from_img(img, url)
                if image:
                    images.append(image)

        seen: set[str] = set()
        result = []
        for image in images:
            if image.url not in seen:
                seen.add(image.url)
                result.append(image)
        return result

    # --- Segédfüggvények -----------------------------------------------------------

    @staticmethod
    def meta_all(soup: BeautifulSoup, key: str) -> list[str]:
        """Az összes <meta property|name=key content=...> értéke."""
        values = []
        for el in soup.find_all("meta"):
            if key in (el.get("property"), el.get("name"), el.get("itemprop")):
                value = clean(el.get("content"))
                if value:
                    values.append(value)
        return values

    @classmethod
    def meta(cls, soup: BeautifulSoup, key: str) -> str | None:
        values = cls.meta_all(soup, key)
        return values[0] if values else None

    @staticmethod
    def select_text(soup: BeautifulSoup, selector: str | None) -> str | None:
        if not selector:
            return None
        el = soup.select_one(selector)
        return clean(el.get_text(" ")) if el else None

    @staticmethod
    def article_ld(soup: BeautifulSoup) -> dict | None:
        """Az első cikk típusú JSON-LD objektum (a @graph-on belül is keres)."""
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(script.string or "")
            except (json.JSONDecodeError, TypeError):
                continue
            stack = as_list(data)
            while stack:
                item = stack.pop(0)
                if not isinstance(item, dict):
                    continue
                if set(as_list(item.get("@type"))) & ARTICLE_LD_TYPES:
                    return item
                stack.extend(as_list(item.get("@graph")))
        return None


# --- Modulszintű segédfüggvények ---------------------------------------------------


def clean(value) -> str | None:
    """Szóközök összevonása; üres szövegből None."""
    if value is None:
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text or None


def first_text(*values) -> str | None:
    for value in values:
        text = clean(value)
        if text:
            return text
    return None


def as_list(value) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def unique(items) -> list:
    seen: set = set()
    return [x for x in items if not (x in seen or seen.add(x))]


def parse_datetime(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None


def excluded(el: Tag, container: Tag, selectors: tuple[str, ...]) -> bool:
    """Az elem (vagy egy őse a containeren belül) illeszkedik-e valamelyik kizáró szelektorra."""
    node = el
    while node is not None and node is not container:
        if any(node.name == s or node.css.match(s) for s in selectors):
            return True
        node = node.parent
    return False


def inside_block(el: Tag, container: Tag) -> bool:
    """Az elem egy másik szöveges blokkon belül van-e (a containeren belül)."""
    node = el.parent
    while node is not None and node is not container:
        if node.name in TEXT_BLOCKS:
            return True
        node = node.parent
    return False


def text_blocks(container: Tag, exclude: tuple[str, ...]) -> str:
    """A container szöveges blokkjai (bekezdések, alcímek, listaelemek), üres sorral elválasztva.

    Az egymásba ágyazott blokkok (pl. <blockquote><p>) szövege csak egyszer szerepel.
    """
    blocks = []
    for el in container.find_all(TEXT_BLOCKS):
        if inside_block(el, container) or excluded(el, container, exclude):
            continue
        text = clean(el.get_text(" "))
        if text:
            blocks.append(text)
    return "\n\n".join(blocks)


def image_from_img(img: Tag, base_url: str) -> ImageDTO | None:
    """<img> elemből ImageDTO; a lusta betöltésű képek data-src attribútumát is nézi."""
    if img.name != "img":
        img = img.find("img")
        if img is None:
            return None
    src = img.get("src") or img.get("data-src") or img.get("data-lazy-src") or img.get("data-original")
    if not src or src.startswith("data:"):
        return None
    url = urljoin(base_url, src.strip())
    if urlparse(url).path.lower().endswith(".svg"):  # ikonok, logók
        return None
    figure = img.find_parent("figure")
    caption = figure.find("figcaption") if figure else None
    return ImageDTO(
        url=url,
        caption=clean(caption.get_text(" ")) if caption else None,
        alt=clean(img.get("alt")),
    )
