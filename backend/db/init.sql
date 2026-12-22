CREATE TABLE IF NOT EXISTS domains (
    id         BIGSERIAL PRIMARY KEY,
    host       TEXT NOT NULL UNIQUE,   -- pl. index.hu (kisbetűs, "www." nélkül)
    slug       TEXT NOT NULL UNIQUE,   -- pl. index-hu, ez a mappa neve a data/html alatt
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS links (
    id            BIGSERIAL PRIMARY KEY,
    domain_id     BIGINT NOT NULL REFERENCES domains (id),
    url           TEXT NOT NULL UNIQUE,
    file_path     TEXT,                 -- data/html-hez képest relatív útvonal, NULL ha még nincs letöltve
    downloaded_at TIMESTAMPTZ,          -- NULL ha még nincs letöltve
    attempts      INTEGER NOT NULL DEFAULT 0,
    last_error    TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS links_domain_idx ON links (domain_id);

-- A még le nem töltött linkek gyors lekérdezéséhez
CREATE INDEX IF NOT EXISTS links_pending_idx ON links (id) WHERE downloaded_at IS NULL;

-- Domainenként regisztrált RSS/Atom csatornák; az elemeik linkjei a links táblába kerülnek
CREATE TABLE IF NOT EXISTS feeds (
    id              BIGSERIAL PRIMARY KEY,
    domain_id       BIGINT NOT NULL REFERENCES domains (id) ON DELETE CASCADE,
    url             TEXT NOT NULL UNIQUE,
    title           TEXT,                 -- a csatorna címe, az első sikeres lekéréskor töltődik ki
    last_fetched_at TIMESTAMPTZ,          -- az utolsó lekérés ideje (sikeres vagy sikertelen)
    last_item_count INTEGER,              -- az utolsó sikeres lekérésben talált linkek száma
    last_added      INTEGER,              -- ebből ennyi volt új link
    last_error      TEXT,                 -- NULL, ha az utolsó lekérés sikeres volt
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS feeds_domain_idx ON feeds (domain_id);
