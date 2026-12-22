"""A cikkek szövegének nyelvi elemzése (HuSpaCy).

A modell egy pip csomag (alapból hu_core_news_md), a `make install-nlp` telepíti.
"""

import logging
import re
import threading

from .config import NLP_MODEL

log = logging.getLogger(__name__)

# Gyakori magyar szavak: ha a cikk nyelve nincs megadva, ezek aránya alapján döntünk
HU_WORDS = frozenset("a az és hogy nem is egy meg de csak már még mint ez azt van volt lesz kell".split())
HU_MIN_RATIO = 0.08
WORD_RE = re.compile(r"\w+")

_lock = threading.Lock()
_nlp = None


class NlpError(Exception):
    """A modell nem tölthető be."""


def is_hungarian(language: str | None, text: str) -> bool:
    """Magyar-e a cikk: a parser által talált nyelv (hu, hu-HU, hu_HU ...) alapján, ha az nincs megadva,
    a gyakori magyar szavak aránya alapján."""
    if language:
        return language.strip().lower()[:2] == "hu"
    words = WORD_RE.findall(text.lower())[:2000]
    return bool(words) and sum(w in HU_WORDS for w in words) / len(words) >= HU_MIN_RATIO


def _paragraph_breaks(doc):
    """A bekezdések (sortörések) után mindig új mondat kezdődik (a cím és a lead végén nincs írásjel)."""
    for token in doc[1:]:
        prev = doc[token.i - 1]
        if prev.is_space and "\n" in prev.text:
            token.is_sent_start = True
    return doc


def _get_nlp():
    global _nlp
    if _nlp is None:
        try:
            import huspacy
            from spacy.language import Language

            if not Language.has_factory("paragraph_breaks"):
                Language.component("paragraph_breaks", func=_paragraph_breaks)
            nlp = huspacy.load(NLP_MODEL)
        except (ImportError, OSError) as exc:
            raise NlpError(
                f"A(z) {NLP_MODEL} modell nem tölthető be ({exc}). Telepítés: make install-nlp"
            ) from exc
        nlp.add_pipe("paragraph_breaks", before="parser")
        _nlp = nlp
        log.info("HuSpaCy modell betöltve: %s %s", nlp.meta["name"], nlp.meta["version"])
    return _nlp


def model_name() -> str:
    meta = _get_nlp().meta
    return f"{meta['lang']}_{meta['name']}-{meta['version']}"


def _entity_lemma(ent) -> str:
    """Az entitás szótári alakja: az utolsó szó lemmája, a többi változatlan (Belgrádtól -> Belgrád)."""
    *head, last = [t for t in ent if not t.is_space]
    return "".join(t.text_with_ws for t in head) + (last.lemma_ or last.text)


def analyze(text: str) -> dict:
    """A szöveg elemzése. Az eredményben a karakterpozíciók a szövegre vonatkoznak, a "head" és a
    "start_token"/"end_token" a tokenek "i" sorszámára (a szóköz/sortörés tokenek kimaradnak, de a
    sorszámozásban szerepelnek)."""
    with _lock:  # a pipeline nem szálbiztos
        nlp = _get_nlp()
        doc = nlp(text)
        model = model_name()

    sentences = []
    sent_of = {}
    for sent in doc.sents:
        words = [t for t in sent if not t.is_space]
        if not words:
            continue
        for t in words:
            sent_of[t.i] = len(sentences)
        sentences.append({"start": words[0].idx, "end": words[-1].idx + len(words[-1].text)})

    tokens = [
        {
            "i": t.i,
            "text": t.text,
            "start": t.idx,
            "lemma": t.lemma_,
            "pos": t.pos_,
            "tag": t.tag_,
            "morph": str(t.morph),
            "dep": t.dep_,
            "head": t.head.i,
            "sent": sent_of.get(t.i),
            "is_stop": t.is_stop,
            "ent": t.ent_type_ or None,
        }
        for t in doc
        if not t.is_space
    ]

    entities = [
        {
            "text": ent.text,
            "lemma": _entity_lemma(ent),
            "label": ent.label_,
            "start": ent.start_char,
            "end": ent.end_char,
            "start_token": ent.start,
            "end_token": ent.end,
        }
        for ent in doc.ents
        if ent.text.strip()
    ]

    return {"model": model, "sentences": sentences, "tokens": tokens, "entities": entities}
