"""Parancssori felület.

Használat (a backend mappából): python -m newsdata.cli <parancs> ...
"""

import argparse
import logging
import sys

from . import repository as repo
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
                _, _, is_new = repo.ensure_link(conn, validate_url(url))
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

    args = parser.parse_args()
    with repo.connect() as conn:
        repo.ensure_schema(conn)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
