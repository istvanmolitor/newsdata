"""Domainenkénti cikk-parserek.

Új domain parsere: egy modul ebben a csomagban, benne egy BaseParser (vagy GenericParser) leszármazott
a `domains` attribútummal, pl.

    class PeldaHuParser(BaseParser):
        domains = ("pelda.hu",)
        content_selector = "div.cikk-szoveg"

A csomag moduljai importáláskor betöltődnek, a parser automatikusan regisztrálódik.
Az ismeretlen domainekre a GenericParser vonatkozik.
"""

import importlib
import pkgutil

from .base import LINK_TYPES, ArticleDTO, BaseParser, ImageDTO, LinkType, ParseError
from .generic import GenericParser

__all__ = [
    "LINK_TYPES",
    "ArticleDTO",
    "BaseParser",
    "GenericParser",
    "ImageDTO",
    "LinkType",
    "ParseError",
    "get_parser",
    "registered_parsers",
]

_REGISTRY: dict[str, BaseParser] = {}


def _subclasses(cls: type) -> list[type]:
    return [c for sub in cls.__subclasses__() for c in (sub, *_subclasses(sub))]


def _load() -> None:
    for module in pkgutil.iter_modules(__path__):
        if not module.name.startswith("_"):
            importlib.import_module(f"{__name__}.{module.name}")
    for cls in _subclasses(BaseParser):
        for host in cls.domains:
            if host in _REGISTRY:
                raise RuntimeError(f"A(z) {host} domainhez két parser is tartozik: {_REGISTRY[host].name}, {cls.__name__}")
            _REGISTRY[host] = cls()


def get_parser(host: str) -> BaseParser:
    """A host parsere. Aldomainre (pl. m.index.hu) a szülő domain parsere vonatkozik, ha nincs sajátja."""
    parts = host.lower().removeprefix("www.").split(".")
    for i in range(len(parts) - 1):
        parser = _REGISTRY.get(".".join(parts[i:]))
        if parser:
            return parser
    return _GENERIC


def registered_parsers() -> dict[str, str]:
    """host -> parser neve"""
    return {host: parser.name for host, parser in sorted(_REGISTRY.items())}


_GENERIC = GenericParser()
_load()
