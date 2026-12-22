from bs4 import BeautifulSoup

from .base import BaseParser


class IndexHuParser(BaseParser):
    domains = ("index.hu",)

    title_selector = "h1"
    lead_selector = "div.lead"
    content_selector = "div.cikk-torzs"
    content_exclude = BaseParser.content_exclude + (
        ".iap",
        ".miniapp",
        ".google-pref-banner",
        ".cikk-bottom-text-ad",
        ".social-follow",
        ".ajanlo",
    )

    def extract_section(self, soup: BeautifulSoup, ld: dict) -> str | None:
        # A címkék közül az első a rovat
        return self.select_text(soup, ".cikk-cimkek a") or super().extract_section(soup, ld)
