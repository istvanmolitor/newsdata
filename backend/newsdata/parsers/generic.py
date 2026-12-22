"""Általános parser azokhoz a domainekhez, amelyeknek nincs saját parsere."""

from .base import BaseParser


class GenericParser(BaseParser):
    """Csak metaadatokra (JSON-LD, OpenGraph) és általános szelektorokra támaszkodik."""

    content_selector = '[itemprop="articleBody"], article .article-body, article .entry-content, article'
