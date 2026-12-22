"""Parancssori felület.

Használat (a backend mappából): python -m newsdata.cli <parancs> ...
"""

import argparse
import logging
import sys

from . import repository as repo
from .nlp import NlpError
from .parsers import LINK_TYPES, registered_parsers
from .search import SearchError
from .scraper import normalize_host, validate_url


def cmd_save(args: argparse.Namespace) -> int:
    with repo.connect() as conn:
        try:
            link_id, slug, _ = repo.ensure_link(conn, validate_url(args.url))
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
        target = repo.download_link(conn, link_id, args.url, slug)
    return 0 if target else 1


def cmd_add(args: argparse.Namespace) -> int:
    urls = list(args.urls)
    if args.file:
        with open(args.file, encoding="utf-8") as f:
            urls += [line.strip() for line in f if line.strip()]
    if not urls:
        print("Nincs megadva link.", file=sys.stderr)
        return 1

    added = existing = invalid = 0
    with repo.connect() as conn:
        for url in urls:
            try:
                _, _, is_new = repo.ensure_link(conn, validate_url(url), args.type)
            except ValueError as exc:
                print(exc, file=sys.stderr)
                invalid += 1
                continue
            if is_new:
                added += 1
            else:
                existing += 1
    print(f"Felvéve: {added} új link, {existing} már szerepelt, {invalid} érvénytelen")
    return 0 if invalid == 0 else 1


def cmd_download(args: argparse.Namespace) -> int:
    with repo.connect() as conn:
        ok, failed = repo.download_pending(conn, args.limit)
    print(f"Kész: {ok} sikeres, {failed} sikertelen")
    return 0 if failed == 0 else 1


def cmd_feed_add(args: argparse.Namespace) -> int:
    try:
        host = normalize_host(args.domain)
        with repo.connect() as conn:
            domain_id, _, _ = repo.get_or_create_domain(conn, host)
            _, created = repo.add_feed(conn, domain_id, args.url)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"{'Regisztrálva' if created else 'Már szerepelt'}: {args.url} ({host})")
    return 0


def cmd_feeds(args: argparse.Namespace) -> int:
    with repo.connect() as conn:
        domain_id = None
        if args.domain:
            found = repo.find_domain(conn, normalize_host(args.domain))
            if not found:
                print(f"Ismeretlen domain: {args.domain}", file=sys.stderr)
                return 1
            domain_id = found[0]
        results = repo.import_all_feeds(conn, domain_id)
        new_ids = [i for r in results for i in r["new_ids"]]
        errors = sum(1 for r in results if r["error"])
        print(f"{len(results)} csatorna, {len(new_ids)} új link, {errors} hibás csatorna")
        if args.download and new_ids:
            ok, failed = repo.download_pending(conn, len(new_ids), only_ids=new_ids)
            print(f"Letöltés: {ok} sikeres, {failed} sikertelen")
    return 0 if errors == 0 else 1


def find_domain_id(conn, domain: str | None) -> int | None:
    """A -d/--domain kapcsoló domainjének id-ja. LookupError, ha ismeretlen."""
    if not domain:
        return None
    found = repo.find_domain(conn, normalize_host(domain))
    if not found:
        raise LookupError(f"Ismeretlen domain: {domain}")
    return found[0]


def cmd_parse(args: argparse.Namespace) -> int:
    with repo.connect() as conn:
        try:
            domain_id = find_domain_id(conn, args.domain)
        except LookupError as exc:
            print(exc, file=sys.stderr)
            return 1
        ok, skipped, failed = repo.parse_pending(conn, args.limit, domain_id, args.reparse)
    print(f"Feldolgozva: {ok} cikk, {skipped} nem cikk, {failed} hibás")
    return 0 if failed == 0 else 1


def cmd_reclassify(args: argparse.Namespace) -> int:
    with repo.connect() as conn:
        try:
            domain_id = find_domain_id(conn, args.domain)
        except LookupError as exc:
            print(exc, file=sys.stderr)
            return 1
        changed = repo.reclassify_links(conn, domain_id)
    print(f"{changed} link típusa módosult")
    return 0


def cmd_faces(args: argparse.Namespace) -> int:
    with repo.connect() as conn:
        try:
            domain_id = find_domain_id(conn, args.domain)
        except LookupError as exc:
            print(exc, file=sys.stderr)
            return 1
        with_face, without_face, failed = repo.detect_pending_faces(conn, args.limit, domain_id, args.recheck)
    print(f"Arcfelismerés: {with_face} képen van arc, {without_face} képen nincs, {failed} hibás")
    return 0 if failed == 0 else 1


def cmd_nlp(args: argparse.Namespace) -> int:
    with repo.connect() as conn:
        try:
            domain_id = find_domain_id(conn, args.domain)
            analyzed, skipped, failed = repo.analyze_pending(conn, args.limit, domain_id, args.reanalyze)
        except (LookupError, NlpError) as exc:
            print(exc, file=sys.stderr)
            return 1
    print(f"Nyelvi elemzés: {analyzed} cikk elemezve, {skipped} nem magyar, {failed} hibás")
    return 0 if failed == 0 else 1


def cmd_persons(args: argparse.Namespace) -> int:
    with repo.connect() as conn:
        try:
            domain_id = find_domain_id(conn, args.domain)
        except LookupError as exc:
            print(exc, file=sys.stderr)
            return 1
        articles, links, created = repo.extract_pending_persons(conn, args.limit, domain_id, args.rebuild)
    print(f"Személyek: {articles} cikk feldolgozva, {links} említett személy, ebből {created} új")
    return 0


def cmd_wiki(args: argparse.Namespace) -> int:
    with repo.connect() as conn:
        counts, new_links = repo.link_pending_persons(conn, args.limit, args.recheck)
        print(
            f"Wikipédia: {counts['found']} megtalálva, {counts['not_found']} nincs szócikk, "
            f"{counts['disambiguation']} egyértelműsítő lap, {counts['not_person']} nem személy, "
            f"{counts['error']} hibás; {len(new_links)} új person-wiki link"
        )
        if args.download and new_links:
            ok, failed = repo.download_pending(conn, len(new_links), only_ids=new_links)
            print(f"Letöltés: {ok} sikeres, {failed} sikertelen")
    return 0 if counts["error"] == 0 else 1


def cmd_index(args: argparse.Namespace) -> int:
    with repo.connect() as conn:
        try:
            domain_id = find_domain_id(conn, args.domain)
            if args.recreate:
                repo.search.delete_index()
                args.reindex = True
            indexed, failed = repo.index_pending(conn, args.limit, domain_id, args.reindex)
            removed = repo.prune_index(conn)
        except (LookupError, SearchError) as exc:
            print(exc, file=sys.stderr)
            return 1
    print(f"Elasticsearch: {indexed} cikk indexelve, {failed} hibás, {removed} törölt cikk eltávolítva")
    return 0 if failed == 0 else 1


def cmd_similar(args: argparse.Namespace) -> int:
    with repo.connect() as conn:
        try:
            domain_id = find_domain_id(conn, args.domain)
            if not args.no_index:
                indexed, index_failed = repo.index_pending(conn, args.limit, domain_id)
                if indexed or index_failed:
                    print(f"Elasticsearch: {indexed} cikk indexelve, {index_failed} hibás")
            articles, links, failed = repo.find_pending_similarities(conn, args.limit, domain_id, args.recompute)
        except (LookupError, SearchError) as exc:
            print(exc, file=sys.stderr)
            return 1
    print(f"Hasonló cikkek: {articles} cikk feldolgozva, {links} kapcsolat mentve, {failed} hibás")
    return 0 if failed == 0 else 1


def cmd_parsers(_: argparse.Namespace) -> int:
    for host, name in registered_parsers().items():
        print(f"{host:30} {name}")
    print(f"{'(minden más)':30} GenericParser")
    return 0


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description="newsdata parancsok")
    subparsers = parser.add_subparsers(dest="command", required=True)

    save = subparsers.add_parser("save", help="Egy oldal azonnali letöltése és rögzítése az adatbázisban")
    save.add_argument("url", help="A letöltendő oldal URL-je")
    save.set_defaults(func=cmd_save)

    add = subparsers.add_parser("add", help="Linkek felvétele letöltendőként")
    add.add_argument("urls", nargs="*", help="Egy vagy több URL")
    add.add_argument("-f", "--file", help="Fájl, soronként egy URL-lel")
    add.add_argument("-t", "--type", choices=LINK_TYPES, help="A linkek típusa (alapból a domain parsere dönti el)")
    add.set_defaults(func=cmd_add)

    download = subparsers.add_parser("download", help="Még le nem töltött linkek letöltése")
    download.add_argument("limit", type=int, help="Legfeljebb ennyi linket tölt le")
    download.set_defaults(func=cmd_download)

    feed_add = subparsers.add_parser("feed-add", help="RSS csatorna regisztrálása egy domainhez")
    feed_add.add_argument("domain", help="pl. index.hu (ha még nincs, létrejön)")
    feed_add.add_argument("url", help="A csatorna URL-je")
    feed_add.set_defaults(func=cmd_feed_add)

    feeds = subparsers.add_parser("feeds", help="A csatornák lekérése, az új linkek felvétele")
    feeds.add_argument("-d", "--domain", help="Csak ennek a domainnek a csatornái")
    feeds.add_argument("--download", action="store_true", help="Az új linkek azonnali letöltése")
    feeds.set_defaults(func=cmd_feeds)

    parse = subparsers.add_parser("parse", help="A letöltött cikkek feldolgozása az articles táblába")
    parse.add_argument("limit", type=int, nargs="?", default=1000, help="Legfeljebb ennyi linket dolgoz fel")
    parse.add_argument("-d", "--domain", help="Csak ennek a domainnek a linkjei")
    parse.add_argument("--reparse", action="store_true", help="A már feldolgozott cikkeket is újra feldolgozza")
    parse.set_defaults(func=cmd_parse)

    reclassify = subparsers.add_parser("reclassify", help="A page típusú linkek típusának újbóli megállapítása")
    reclassify.add_argument("-d", "--domain", help="Csak ennek a domainnek a linkjei")
    reclassify.set_defaults(func=cmd_reclassify)

    faces = subparsers.add_parser("faces", help="Arcfelismerés a cikkek képein, az arcképek a data/faces mappába")
    faces.add_argument("limit", type=int, nargs="?", default=1000, help="Legfeljebb ennyi képet vizsgál")
    faces.add_argument("-d", "--domain", help="Csak ennek a domainnek a képei")
    faces.add_argument("--recheck", action="store_true", help="A már vizsgált képeket is újra vizsgálja")
    faces.set_defaults(func=cmd_faces)

    nlp = subparsers.add_parser("nlp", help="A magyar cikkek nyelvi elemzése (HuSpaCy), az eredmény az articles.nlp mezőbe")
    nlp.add_argument("limit", type=int, nargs="?", default=1000, help="Legfeljebb ennyi cikket elemez")
    nlp.add_argument("-d", "--domain", help="Csak ennek a domainnek a cikkei")
    nlp.add_argument("--reanalyze", action="store_true", help="A már elemzett cikkeket is újra elemzi")
    nlp.set_defaults(func=cmd_nlp)

    persons = subparsers.add_parser(
        "persons", help="Az elemzett cikkekben említett személyek felvétele a persons táblába"
    )
    persons.add_argument("limit", type=int, nargs="?", default=10000, help="Legfeljebb ennyi cikket dolgoz fel")
    persons.add_argument("-d", "--domain", help="Csak ennek a domainnek a cikkei")
    persons.add_argument("--rebuild", action="store_true", help="A már feldolgozott cikkeket is újra feldolgozza")
    persons.set_defaults(func=cmd_persons)

    wiki = subparsers.add_parser(
        "wiki",
        help="A személyek Wikipédia-szócikkének megkeresése: kitölti a linkjüket, a szócikket person-wiki "
        "linkként felveszi letöltendőként, és lementi a képét a data/persons mappába",
    )
    wiki.add_argument("limit", type=int, nargs="?", default=1000, help="Legfeljebb ennyi személyt keres")
    wiki.add_argument("--recheck", action="store_true", help="A már keresett személyeket is újra keresi")
    wiki.add_argument("--download", action="store_true", help="Az új szócikkek azonnali letöltése (és feldolgozása)")
    wiki.set_defaults(func=cmd_wiki)

    index = subparsers.add_parser("index", help="A cikkek indexelése az Elasticsearch-ben")
    index.add_argument("limit", type=int, nargs="?", default=100000, help="Legfeljebb ennyi cikket indexel")
    index.add_argument("-d", "--domain", help="Csak ennek a domainnek a cikkei")
    index.add_argument("--reindex", action="store_true", help="A már indexelt cikkeket is újra indexeli")
    index.add_argument("--recreate", action="store_true", help="Az index törlése és újbóli felépítése")
    index.set_defaults(func=cmd_index)

    similar = subparsers.add_parser(
        "similar",
        help="A hasonló cikkek megkeresése az Elasticsearch-ben (± egy héten belül), és mentése az "
        "article_similarities táblába",
    )
    similar.add_argument("limit", type=int, nargs="?", default=10000, help="Legfeljebb ennyi cikket dolgoz fel")
    similar.add_argument("-d", "--domain", help="Csak ennek a domainnek a cikkei")
    similar.add_argument("--recompute", action="store_true", help="A már feldolgozott cikkeket is újra feldolgozza")
    similar.add_argument("--no-index", action="store_true", help="Előtte ne indexelje a még nem indexelt cikkeket")
    similar.set_defaults(func=cmd_similar)

    parsers = subparsers.add_parser("parsers", help="A regisztrált domain parserek listája")
    parsers.set_defaults(func=cmd_parsers)

    args = parser.parse_args()
    with repo.connect() as conn:
        repo.ensure_schema(conn)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
