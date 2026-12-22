# newsdata

## Felépítés

- `backend/` – Python (FastAPI + CLI)
  - `newsdata/config.py` – beállítások (`DATABASE_URL`, `HTML_DIR`, `CORS_ORIGINS` env változók)
  - `newsdata/scraper.py` – URL-kezelés, HTML letöltés és mentés
  - `newsdata/feeds.py` – RSS/Atom csatornák letöltése, feldolgozása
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
```

## API

| Metódus | Útvonal | Leírás |
|---|---|---|
| GET | `/api/domains` | domainek linkszámokkal |
| POST | `/api/domains` | új domain `{"host": "index.hu"}` |
| GET | `/api/domains/{domain}` | egy domain linkszámai (`/links/count` alias) |
| GET | `/api/domains/{domain}/links?status=&limit=&offset=` | a domain linkjei |
| POST | `/api/links` | linkek felvétele `{"urls": [...], "download": true}` |
| GET | `/api/feeds` | az összes RSS csatorna |
| GET | `/api/domains/{domain}/feeds` | a domain csatornái |
| POST | `/api/domains/{domain}/feeds` | csatorna regisztrálása `{"url": "https://.../rss"}` |
| DELETE | `/api/feeds/{id}` | csatorna törlése (a felvett linkek maradnak) |
| POST | `/api/feeds/{id}/fetch?download=` | egy csatorna linkjeinek felvétele |
| POST | `/api/domains/{domain}/feeds/fetch?download=` | a domain összes csatornája |
| POST | `/api/feeds/fetch?download=` | az összes csatorna |
