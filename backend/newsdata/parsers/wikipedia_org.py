"""Wikipédia szócikkek (minden nyelvi változat, pl. hu.wikipedia.org)."""

from urllib.parse import unquote, urljoin, urlparse

from bs4 import BeautifulSoup

from .base import BaseParser, ImageDTO, clean, excluded, image_from_img, unique


class WikipediaParser(BaseParser):
    domains = ("wikipedia.org",)

    # A szócikkek URL-je nem dátumos, a típusukat (pl. person-wiki) a felvételkor kapják meg
    article_url_patterns = ()

    title_selector = "h1#firstHeading"
    content_selector = "#mw-content-text .mw-parser-output"
    content_exclude = BaseParser.content_exclude + (
        "table",  # infobox, navigációs és adattáblák
        "figure",
        "style",
        "sup.reference",
        ".mw-editsection",
        ".hatnote",
        ".noprint",
        ".navbox",
        ".navbox-styles",
        ".metadata",
        ".reflist",
        ".references",
        ".mw-references-wrap",
        ".refbegin",
        ".thumb",
        ".toc",
        ".sisterproject",
        ".mw-empty-elt",
        "#toc",
    )

    # A bekezdéseken belül is eltávolítandók (hivatkozásjelek, [szerkesztés] linkek)
    inline_remove = ("sup.reference", ".mw-editsection", "style", ".noprint")

    def soup(self, html: str) -> BeautifulSoup:
        soup = super().soup(html)
        for el in soup.select(", ".join(self.inline_remove)):
            el.decompose()
        return soup

    def extract_title(self, soup: BeautifulSoup, ld: dict) -> str | None:
        return self.select_text(soup, self.title_selector) or clean(ld.get("name")) or super().extract_title(soup, ld)

    def extract_lead(self, soup: BeautifulSoup, ld: dict) -> str | None:
        """A szócikk első (nem üres) bekezdése."""
        container = self.content_container(soup)
        if container is None:
            return None
        for p in container.find_all("p"):
            if excluded(p, container, self.content_exclude):
                continue
            text = clean(p.get_text(" "))
            if text:
                return text
        return None

    def extract_content(self, soup: BeautifulSoup, ld: dict) -> str | None:
        """A cikktörzs a lead nélkül (a lead külön mezőben van)."""
        content = super().extract_content(soup, ld)
        lead = self.extract_lead(soup, ld)
        if content and lead and content.startswith(lead):
            content = content[len(lead) :].lstrip() or None
        return content

    def extract_section(self, soup: BeautifulSoup, ld: dict) -> str | None:
        return "Wikipédia"

    def extract_tags(self, soup: BeautifulSoup, ld: dict) -> list[str]:
        """A szócikk (látható) kategóriái."""
        return unique(t for a in soup.select("#mw-normal-catlinks li a") if (t := clean(a.get_text(" "))))

    def extract_images(self, soup: BeautifulSoup, ld: dict, url: str) -> list[ImageDTO]:
        """A fő kép (og:image), utána a szócikk ábrái (figure); a zászlók, ikonok kimaradnak."""
        images: list[ImageDTO] = []
        if src := self.meta(soup, "og:image"):
            images.append(ImageDTO(url=urljoin(url, src), is_main=True))
        container = self.content_container(soup)
        if container is not None:
            for figure in container.select("figure"):
                image = image_from_img(figure, url)
                if image:
                    images.append(image)
        seen: set[str] = set()
        return [i for i in images if not (i.url in seen or seen.add(i.url))]


def wikipedia_title(url: str) -> str | None:
    """A szócikk címe a /wiki/<cím> alakú URL-ből (szóközzel, dekódolva), különben None."""
    path = urlparse(url).path
    if not path.startswith("/wiki/") or len(path) <= len("/wiki/"):
        return None
    return unquote(path[len("/wiki/") :]).replace("_", " ")
