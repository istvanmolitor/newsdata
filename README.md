# newsdata

## Felépítés

- `backend/` – Python (FastAPI + CLI)
  - `newsdata/config.py` – beállítások (`DATABASE_URL`, `HTML_DIR`, `CORS_ORIGINS` env változók)
  - `newsdata/scraper.py` – URL-kezelés, HTML letöltés és mentés
  - `newsdata/feeds.py` – RSS/Atom csatornák letöltése, feldolgozása
  - `newsdata/parsers/` – domainenkénti cikk-parserek (`base.py`: közös ős `BaseParser`, DTO-k `ArticleDTO`, `ImageDTO`; `index_hu.py`, `telex_hu.py`; a többi domainre `GenericParser`)
  - `newsdata/repository.py` – adatbázis-műveletek
  - `newsdata/api.py` – HTTP API (`/api/...`)
  - `newsdata/cli.py` – parancssori felület
  - `db/init.sql` – séma (a backend és a CLI induláskor lefuttatja, így az új táblák meglévő adatbázisban is létrejönnek)
- `frontend/` – Vue 3 + Vite
- `data/html/` – letöltött oldalak

## Indítás

```bash
make install   # virtualenv + pip csomagok + npm csomagok
make dev       # Postgres + backend (:8000) + frontend (:5173), Ctrl+C mindet leállítja
```

További parancsok: `make help`. Portok felülírhatók: `make dev API_PORT=8001 WEB_PORT=5174`.

## CLI

```bash
make add URLS="https://index.hu/... https://telex.hu/..."   # vagy: make add FILE=linkek.txt
make download LIMIT=100
make save URL=https://index.hu/...
make feed-add DOMAIN=index.hu URL=https://index.hu/24ora/rss/   # RSS csatorna regisztrálása
make feeds [DOMAIN=index.hu] [DOWNLOAD=1]                       # csatornák lekérése, linkek felvétele
make parse [LIMIT=1000] [DOMAIN=index.hu] [REPARSE=1]           # letöltött cikkek feldolgozása az articles táblába
make reclassify [DOMAIN=index.hu]                               # a "page" linkek típusának újbóli megállapítása
make parsers                                                    # regisztrált domain parserek
```

## Linktípusok és cikkek

Minden link típusa `article`, `page`, `rss`, `sitemap` vagy `robotstxt`. Felvételkor a domain parsere
az URL-ből állapítja meg (`BaseParser.link_type`), az RSS csatornák elemei alapból `article`-ök.

Letöltés után az `article` linkeket (és azokat a `page` linkeket, amelyek HTML-je cikknek bizonyul:
`og:type=article` vagy NewsArticle JSON-LD) a domain parsere `ArticleDTO`-vá alakítja; ez az `articles`
táblába, a képek linkjei az `article_images` táblába kerülnek. A már letöltött linkeket a `make parse` dolgozza fel.

Új domain parsere: egy új modul a `backend/newsdata/parsers/` mappában, benne egy `BaseParser`
leszármazott `domains = ("pelda.hu",)` attribútummal és szelektorokkal (`content_selector`,
`lead_selector`, `main_image_selector`, `content_exclude`), szükség esetén felülírt `extract_*`
metódusokkal. A parser automatikusan regisztrálódik.

## API

| Metódus | Útvonal | Leírás |
|---|---|---|
| GET | `/api/domains` | domainek linkszámokkal |
| POST | `/api/domains` | új domain `{"host": "index.hu"}` |
| GET | `/api/domains/{domain}` | egy domain linkszámai (`/links/count` alias) |
| GET | `/api/domains/{domain}/links?status=&type=&limit=&offset=` | a domain linkjei |
| POST | `/api/links` | linkek felvétele `{"urls": [...], "download": true, "type": "article"}` (`type` elhagyható) |
| POST | `/api/links/{id}/parse` | egy letöltött link (újra)feldolgozása |
| GET | `/api/articles?domain=&q=&limit=&offset=` | cikkek, legfrissebb elöl |
| GET | `/api/articles/{id}` | egy cikk szöveggel és képekkel |
| GET | `/api/domains/{domain}/articles` | a domain cikkei |
| POST | `/api/domains/{domain}/articles/parse?reparse=` | a domain letöltött cikkeinek feldolgozása |
| GET | `/api/parsers` | regisztrált domain parserek |
| GET | `/api/feeds` | az összes RSS csatorna |
| GET | `/api/domains/{domain}/feeds` | a domain csatornái |
| POST | `/api/domains/{domain}/feeds` | csatorna regisztrálása `{"url": "https://.../rss"}` |
| DELETE | `/api/feeds/{id}` | csatorna törlése (a felvett linkek maradnak) |
| POST | `/api/feeds/{id}/fetch?download=` | egy csatorna linkjeinek felvétele |
| POST | `/api/domains/{domain}/feeds/fetch?download=` | a domain összes csatornája |
| POST | `/api/feeds/fetch?download=` | az összes csatorna |
