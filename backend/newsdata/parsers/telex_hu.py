from bs4 import BeautifulSoup

from .base import BaseParser, clean


class TelexHuParser(BaseParser):
    domains = ("telex.hu",)

    title_selector = "h1"
    content_selector = "div.article-html-content"
    main_image_selector = ".article_img img"
    content_exclude = BaseParser.content_exclude + (".ad", "figure.media", ".fb-box", ".recommendation")

    def extract_section(self, soup: BeautifulSoup, ld: dict) -> str | None:
        # A breadcrumb második eleme a rovat (Telex > Gazdaság > cím)
        crumbs = (ld.get("breadcrumb") or {}).get("itemListElement") or []
        if len(crumbs) >= 3:
            return clean(crumbs[1].get("name"))
        return super().extract_section(soup, ld)
