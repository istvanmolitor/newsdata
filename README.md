# newsdata

## Felépítés

- `backend/` – Python (FastAPI + CLI)
  - `newsdata/config.py` – beállítások (`DATABASE_URL`, `HTML_DIR`, `CORS_ORIGINS` env változók)
  - `newsdata/scraper.py` – URL-kezelés, HTML letöltés és mentés
  - `newsdata/feeds.py` – RSS/Atom csatornák letöltése, feldolgozása
  - `newsdata/parsers/` – domainenkénti cikk-parserek (`base.py`: közös ős `BaseParser`, DTO-k `ArticleDTO`, `ImageDTO`; `index_hu.py`, `telex_hu.py`; a többi domainre `GenericParser`)
  - `newsdata/search.py` – Elasticsearch: indexelés, keresés, hasonló cikkek (`ES_URL`, `ES_INDEX` env változók)
  - `newsdata/nlp.py` – a magyar cikkek nyelvi elemzése (HuSpaCy)
  - `newsdata/repository.py` – adatbázis-műveletek
  - `newsdata/api.py` – HTTP API (`/api/...`)
  - `newsdata/cli.py` – parancssori felület
  - `db/init.sql` – séma (a backend és a CLI induláskor lefuttatja, így az új táblák meglévő adatbázisban is létrejönnek)
- `frontend/` – Vue 3 + Vite
- `data/html/` – letöltött oldalak
- `data/faces/` – a cikkek képeiről kivágott arcképek (`<domain slug>/<kép id / 1000>/<kép id>_<n>.jpg`)
- `data/persons/` – a személyek Wikipédia-szócikkének képei (`<személy id / 1000>/<személy id>_<url hash>.<kiterjesztés>`)
- `data/models/` – az arcfelismerő modell (első használatkor letöltődik)

## Indítás

```bash
make install   # virtualenv + pip csomagok + HuSpaCy modell + npm csomagok
make dev       # Postgres + Elasticsearch + backend (:8000) + frontend (:5173), Ctrl+C mindet leállítja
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
make faces [LIMIT=1000] [DOMAIN=index.hu] [RECHECK=1]           # arcfelismerés a cikkek képein
make nlp [LIMIT=1000] [DOMAIN=index.hu] [REANALYZE=1]           # a magyar cikkek nyelvi elemzése (HuSpaCy)
make persons [LIMIT=10000] [DOMAIN=index.hu] [REBUILD=1]        # az elemzett cikkek személyeinek felvétele
make wiki [LIMIT=1000] [RECHECK=1] [DOWNLOAD=1]                  # a személyek Wikipédia-szócikke és képe
make index [DOMAIN=index.hu] [REINDEX=1] [RECREATE=1]          # a cikkek indexelése az Elasticsearch-ben
make similar [LIMIT=10000] [DOMAIN=index.hu] [RECOMPUTE=1]       # hasonló cikkek mentése (article_similarities)
make parsers                                                    # regisztrált domain parserek
```

## Linktípusok és cikkek

Minden link típusa `article`, `page`, `rss`, `sitemap` vagy `robotstxt`. Felvételkor a domain parsere
az URL-ből állapítja meg (`BaseParser.link_type`), az RSS csatornák elemei alapból `article`-ök.

Letöltés után az `article` linkeket (és azokat a `page` linkeket, amelyek HTML-je cikknek bizonyul:
`og:type=article` vagy NewsArticle JSON-LD) a domain parsere `ArticleDTO`-vá alakítja; ez az `articles`
táblába, a képek linkjei az `article_images` táblába kerülnek. A már letöltött linkeket a `make parse` dolgozza fel.

## Arcfelismerés

A `make faces` letölti a még nem vizsgált képeket, és megkeresi rajtuk az arcokat (OpenCV YuNet detektor,
`newsdata/faces.py`). Az eredmény az `article_images.has_face` mezőbe kerül (`NULL`: még nem vizsgált, vagy a kép
nem tölthető le / nem dekódolható, ilyenkor a hiba a `face_error` mezőben). A talált arcok befoglaló téglalapja és
a detektor magabiztossága az `image_faces` táblába, a kivágott arcképek a `data/faces/` mappába kerülnek.
Az érzékenység a `FACE_SCORE_THRESHOLD` env változóval állítható (alapból 0.8). Újrafeldolgozáskor a cikkben
megmaradó képek eredménye megmarad, az eltűnt képek arcképei törlődnek.

## Szöveg és nyelvi elemzés

Az `articles.text` generált oszlop a cikk sima szövege: cím, lead és törzs, üres sorral elválasztva
(`GET /api/articles/{id}/text`). A `make nlp` ezt a szöveget elemzi a [HuSpaCy](https://github.com/huspacy/huspacy)
modellel (`newsdata/nlp.py`), ha a cikk magyar nyelvű (a parser által talált `language` alapján, ennek
hiányában a gyakori magyar szavak aránya alapján). A bekezdéshatárok mindig mondathatárok.

Az eredmény az `articles` tábla mezőibe kerül:

- `nlp` (JSONB): `model`; `sentences` (`start`, `end`); `tokens` (`i`, `text`, `start`, `lemma`, `pos`, `tag`,
  `morph`, `dep`, `head`, `sent`, `is_stop`, `ent`); `entities` (`text`, `lemma`, `label`: PER/LOC/ORG/MISC,
  `start`, `end`, `start_token`, `end_token`). A karakterpozíciók a `text` mezőre, a `head` és a `*_token`
  a tokenek `i` sorszámára vonatkoznak (a szóköz/sortörés tokenek nem szerepelnek a listában).
- `nlp_status`: `NULL` (még nem elemzett), `done`, `skipped` (nem magyar nyelvű), `error` (lásd `nlp_error`)
- `nlp_at`: az elemzés ideje

Ha újrafeldolgozáskor a cikk szövege megváltozik, az elemzés törlődik, és a következő `make nlp` újra elkészíti.
A modell pip csomag, a `make install-nlp` telepíti (alapból `hu_core_news_md`; pontosabb, de nagyobb:
`make install-nlp NLP_MODEL=hu_core_news_lg NLP_MODEL_VERSION=...`, és futtatáskor `NLP_MODEL=hu_core_news_lg` env változó).

## Személyek

A `make persons` végigmegy az elemzett cikkeken (`nlp_status = 'done'`), és a `PER` entitások szótári alakjából
létrehozza a hiányzó személyeket a `persons` táblában (`id`, `name`, `wikipedia_url`); a cikk és a személy
kapcsolata, az említések számával, az `article_persons` táblába kerül. Csak a legalább kéttagú, csupa nagybetűvel
kezdődő szóból álló nevekből lesz személy. Egy cikken belül az önálló vezeték- vagy családnév (Orbán, Trump) a
cikkben szereplő teljes névhez (Orbán Viktor, Donald Trump) számít, ha egyértelmű, különben kimarad. A már egy
cikkben sem szereplő, Wikipédia link nélküli személyek a parancs végén törlődnek.
Csak a még fel nem dolgozott, illetve azóta újraelemzett cikkeket veszi sorra (`articles.persons_at`), `REBUILD=1`
esetén mindet. A Wikipédia link a személy oldalán adható meg. A nevek minősége a HuSpaCy névfelismerésén múlik.

A `make wiki` a még nem keresett személyeken megy végig (a legtöbb cikkben szereplő elöl), és a magyar
Wikipédián (`WIKI_LANG`) megkeresi a nevükkel pontosan egyező című szócikket (az átirányításokat követve). Az
egyértelműsítő lapok kimaradnak, és csak olyan szócikk fogadható el, amely a Wikidata szerint emberről szól
(P31 = Q5). Kézzel megadott link esetén nincs ellenőrzés. Találatkor kitölti a `persons.wikipedia_url`-t, a szócikket
`person-wiki` típusú linkként felveszi a `links` táblába letöltendőként (a `hu.wikipedia.org` domain alá; letöltés
után a `WikipediaParser` cikket készít belőle), a szócikk fő képét pedig lementi a `data/persons/` mappába és a
`person_images` táblába. Az eredmény a `persons.wiki_status` mezőbe kerül (`found`, `not_found`, `disambiguation`,
`not_person`); `RECHECK=1` esetén a már keresett személyeket is újra keresi, `DOWNLOAD=1` az új szócikkeket rögtön
le is tölti. Ha a linket kézzel módosítják, a következő futás újra feldolgozza a személyt.

## Keresés és hasonló cikkek (Elasticsearch)

A `make es` elindítja az Elasticsearch-öt (docker compose, `http://localhost:9200`, a `make dev` is elindítja).
A `make index` a még nem indexelt, illetve az indexelés óta újra feldolgozott cikkeket (`articles.es_indexed_at`)
az `articles` indexbe írja (cím, lead, szöveg a beépített `hungarian` elemzővel; domain, rovat, szerzők, címkék,
dátumok), és eltávolítja az indexből az adatbázisból már törölt cikkeket. Hiba esetén az `articles.es_error` mező
mutatja az okát. `REINDEX=1`: mindent újra indexel, `RECREATE=1`: az indexet törli és újraépíti (pl. mapping-változáskor).

Keresés: `GET /api/articles/search?q=...` (és a frontend cikklistájának keresőmezője) – az összes szónak szerepelnie
kell, a pontos kifejezés előnyt kap; a találatok relevancia szerint, kiemelt részletekkel jönnek.

A `make similar` (előtte indexeli a hiányzó cikkeket) minden még nem vizsgált, illetve azóta újraindexelt cikkhez
(`articles.similar_at`) egy `more_like_this` lekérdezéssel megkeresi a hozzá hasonló cikkeket a megjelenésétől
(ennek hiányában a felvételétől) számított ± `SIMILARITY_WINDOW_DAYS` (alapból 7) napon belül, és az
`article_similarities` táblába menti őket (`article_id`, `similar_article_id`, `score`). A `score` az Elasticsearch
pontszáma: nem normált, és nem szimmetrikus, ezért egy cikkpár mindkét irányban szerepelhet (egy később megjelent
cikk a korábbiakhoz mérve kerül be; a `GET /api/articles/{id}/similar` mindkét irányt figyelembe veszi).
Cikkenként legfeljebb `SIMILARITY_MAX` (20) kapcsolat kerül be, legalább `SIMILARITY_MIN_SCORE` (10) pontszámmal.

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
| GET | `/api/articles?domain=&q=&person=&limit=&offset=` | cikkek, legfrissebb elöl |
| GET | `/api/articles/search?q=&domain=&limit=&offset=` | keresés a cikkekben (Elasticsearch), relevancia szerint, kiemelésekkel |
| GET | `/api/articles/{id}` | egy cikk szöveggel és képekkel |
| GET | `/api/articles/{id}/similar?limit=` | a hasonló cikkek (± 1 hét) pontszámmal, az `article_similarities` táblából |
| POST | `/api/articles/{id}/similar` | a cikk indexelése (ha kell) és a hasonló cikkeinek újbóli keresése |
| GET | `/api/domains/{domain}/articles` | a domain cikkei |
| POST | `/api/domains/{domain}/articles/parse?reparse=` | a domain letöltött cikkeinek feldolgozása |
| GET | `/api/images?domain=&q=&face=&limit=&offset=` | a cikkek képei; `q`: képaláírás, alt, cikkcím; `face`: `yes`, `no`, `unchecked`, `error` |
| POST | `/api/articles/{id}/faces` | a cikk képeinek (újbóli) arcfelismerése |
| POST | `/api/domains/{domain}/faces?limit=&recheck=` | a domain még nem vizsgált képeinek arcfelismerése |
| GET | `/api/faces/{id}.jpg` | egy kivágott arckép |
| GET | `/api/articles/{id}/text` | a cikk sima szövege (`text/plain`) |
| GET | `/api/articles/{id}/nlp` | a cikk szövege és a teljes nyelvi elemzés |
| POST | `/api/articles/{id}/nlp` | a cikk (újbóli) nyelvi elemzése |
| POST | `/api/domains/{domain}/nlp?limit=&reanalyze=` | a domain még nem elemzett cikkeinek nyelvi elemzése |
| GET | `/api/persons?q=&limit=&offset=` | személyek, a legtöbb cikkben szereplő elöl |
| GET | `/api/persons/{id}` | egy személy (a cikkei: `/api/articles?person={id}`) |
| PATCH | `/api/persons/{id}` | Wikipédia link beállítása `{"wikipedia_url": "https://hu.wikipedia.org/..."}` |
| POST | `/api/persons/extract?limit=&rebuild=` | a személyek kigyűjtése (mint a `make persons`) |
| POST | `/api/persons/wiki?limit=&recheck=` | a személyek Wikipédia-szócikkének keresése (mint a `make wiki`) |
| POST | `/api/persons/{id}/wiki` | egy személy Wikipédia-szócikkének keresése (link + kép) |
| GET | `/api/person-images/{id}` | egy személy lementett képe |
| GET | `/api/parsers` | regisztrált domain parserek |
| GET | `/api/feeds` | az összes RSS csatorna |
| GET | `/api/domains/{domain}/feeds` | a domain csatornái |
| POST | `/api/domains/{domain}/feeds` | csatorna regisztrálása `{"url": "https://.../rss"}` |
| DELETE | `/api/feeds/{id}` | csatorna törlése (a felvett linkek maradnak) |
| POST | `/api/feeds/{id}/fetch?download=` | egy csatorna linkjeinek felvétele |
| POST | `/api/domains/{domain}/feeds/fetch?download=` | a domain összes csatornája |
| POST | `/api/feeds/fetch?download=` | az összes csatorna |
