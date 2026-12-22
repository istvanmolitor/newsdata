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

-- A link típusa; a meglévő adatbázisokban az oszlopot az ALTER veszi fel
ALTER TABLE links ADD COLUMN IF NOT EXISTS type TEXT NOT NULL DEFAULT 'page'
    CHECK (type IN ('article', 'page', 'rss', 'sitemap', 'robotstxt', 'person-wiki'));

-- A később felvett típusok miatt a CHECK feltételt a meglévő adatbázisokban is frissítjük
-- (person-wiki: egy személy Wikipédia-szócikke, make wiki)
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'links_type_check' AND pg_get_constraintdef(oid) LIKE '%person-wiki%'
    ) THEN
        ALTER TABLE links DROP CONSTRAINT IF EXISTS links_type_check;
        ALTER TABLE links ADD CONSTRAINT links_type_check
            CHECK (type IN ('article', 'page', 'rss', 'sitemap', 'robotstxt', 'person-wiki'));
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS links_domain_type_idx ON links (domain_id, type);

-- A parserek által feldolgozott cikkek, linkenként legfeljebb egy
CREATE TABLE IF NOT EXISTS articles (
    id           BIGSERIAL PRIMARY KEY,
    link_id      BIGINT NOT NULL UNIQUE REFERENCES links (id) ON DELETE CASCADE,
    domain_id    BIGINT NOT NULL REFERENCES domains (id) ON DELETE CASCADE,
    url          TEXT NOT NULL,
    title        TEXT NOT NULL,
    lead         TEXT,
    content      TEXT,                          -- sima szöveg, a bekezdések között üres sor
    authors      TEXT[] NOT NULL DEFAULT '{}',
    published_at TIMESTAMPTZ,
    modified_at  TIMESTAMPTZ,
    section      TEXT,                          -- rovat
    tags         TEXT[] NOT NULL DEFAULT '{}',
    language     TEXT,
    parser       TEXT NOT NULL,                 -- a feldolgozó parser osztály neve
    parsed_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS articles_domain_published_idx ON articles (domain_id, published_at DESC);

-- A cikkek képeinek linkjei (a képeket nem töltjük le)
CREATE TABLE IF NOT EXISTS article_images (
    id         BIGSERIAL PRIMARY KEY,
    article_id BIGINT NOT NULL REFERENCES articles (id) ON DELETE CASCADE,
    url        TEXT NOT NULL,
    caption    TEXT,
    alt        TEXT,
    is_main    BOOLEAN NOT NULL DEFAULT false,  -- a cikk fő (borító) képe
    position   INTEGER NOT NULL,                -- sorrend a cikkben, 0-tól
    UNIQUE (article_id, url)
);

-- Arcfelismerés: NULL, amíg a képet nem vizsgáltuk (vagy a vizsgálat hibára futott, lásd face_error)
ALTER TABLE article_images ADD COLUMN IF NOT EXISTS has_face BOOLEAN;
ALTER TABLE article_images ADD COLUMN IF NOT EXISTS faces_checked_at TIMESTAMPTZ;  -- az utolsó vizsgálat ideje
ALTER TABLE article_images ADD COLUMN IF NOT EXISTS face_error TEXT;               -- NULL, ha sikeres volt

-- A még nem vizsgált képek gyors lekérdezéséhez
CREATE INDEX IF NOT EXISTS article_images_unchecked_idx ON article_images (id) WHERE faces_checked_at IS NULL;

-- A képeken talált arcok; a kivágott arcképek a data/faces mappába kerülnek
CREATE TABLE IF NOT EXISTS image_faces (
    id         BIGSERIAL PRIMARY KEY,
    image_id   BIGINT NOT NULL REFERENCES article_images (id) ON DELETE CASCADE,
    file_path  TEXT NOT NULL,          -- data/faces-hez képest relatív útvonal
    x          INTEGER NOT NULL,       -- az arc befoglaló téglalapja az eredeti képen, pixelben
    y          INTEGER NOT NULL,
    width      INTEGER NOT NULL,
    height     INTEGER NOT NULL,
    score      REAL NOT NULL,          -- a detektor magabiztossága (0–1)
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS image_faces_image_idx ON image_faces (image_id);

-- A cikk sima szövege (cím, lead, törzs, üres sorral elválasztva): ezt elemzi a HuSpaCy
ALTER TABLE articles ADD COLUMN IF NOT EXISTS text TEXT GENERATED ALWAYS AS (
    title || COALESCE(E'\n\n' || NULLIF(lead, ''), '') || COALESCE(E'\n\n' || NULLIF(content, ''), '')
) STORED;

-- Nyelvi elemzés (HuSpaCy), csak a magyar cikkeken. nlp_status: NULL, amíg nem elemeztük (vagy a cikk
-- szövege azóta megváltozott); 'done': kész, az eredmény az nlp mezőben; 'skipped': nem magyar nyelvű;
-- 'error': hiba, lásd nlp_error
ALTER TABLE articles ADD COLUMN IF NOT EXISTS nlp JSONB;  -- {model, sentences, tokens, entities}, a pozíciók a text mezőre vonatkoznak
ALTER TABLE articles ADD COLUMN IF NOT EXISTS nlp_status TEXT CHECK (nlp_status IN ('done', 'skipped', 'error'));
ALTER TABLE articles ADD COLUMN IF NOT EXISTS nlp_at TIMESTAMPTZ;  -- az utolsó elemzés ideje
ALTER TABLE articles ADD COLUMN IF NOT EXISTS nlp_error TEXT;

-- A még nem elemzett cikkek gyors lekérdezéséhez
CREATE INDEX IF NOT EXISTS articles_nlp_pending_idx ON articles (id) WHERE nlp_status IS NULL;

-- A cikkekben említett személyek (a nyelvi elemzés PER entitásaiból, make persons)
CREATE TABLE IF NOT EXISTS persons (
    id            BIGSERIAL PRIMARY KEY,
    name          TEXT NOT NULL UNIQUE,  -- szótári alak, pl. Orbán Viktor
    wikipedia_url TEXT,                  -- NULL, amíg nincs megadva
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Melyik cikk melyik személyt említi, és hányszor
CREATE TABLE IF NOT EXISTS article_persons (
    article_id BIGINT NOT NULL REFERENCES articles (id) ON DELETE CASCADE,
    person_id  BIGINT NOT NULL REFERENCES persons (id) ON DELETE CASCADE,
    mentions   INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (article_id, person_id)
);

CREATE INDEX IF NOT EXISTS article_persons_person_idx ON article_persons (person_id);

-- A személyek kigyűjtésének ideje; ha a cikket azóta újraelemeztük (nlp_at későbbi), újra feldolgozzuk
ALTER TABLE articles ADD COLUMN IF NOT EXISTS persons_at TIMESTAMPTZ;

-- A Wikipédia a domainek között: ide kerülnek a személyek szócikkei (person-wiki linkek, make wiki)
INSERT INTO domains (host, slug) VALUES ('hu.wikipedia.org', 'hu-wikipedia-org') ON CONFLICT DO NOTHING;

-- A Wikipédia-keresés (make wiki) eredménye. wiki_status: NULL, amíg nem kerestük (vagy a linket azóta kézzel
-- módosították); 'found': megvan; 'not_found': nincs ilyen című szócikk; 'disambiguation': egyértelműsítő lap;
-- 'not_person': a szócikk nem emberről szól
ALTER TABLE persons ADD COLUMN IF NOT EXISTS wiki_status TEXT
    CHECK (wiki_status IN ('found', 'not_found', 'disambiguation', 'not_person'));
ALTER TABLE persons ADD COLUMN IF NOT EXISTS wiki_checked_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS persons_wiki_pending_idx ON persons (id) WHERE wiki_checked_at IS NULL;

-- A személyek képei (a Wikipédia-szócikk fő képe); a képfájlok a data/persons mappába kerülnek
CREATE TABLE IF NOT EXISTS person_images (
    id         BIGSERIAL PRIMARY KEY,
    person_id  BIGINT NOT NULL REFERENCES persons (id) ON DELETE CASCADE,
    url        TEXT NOT NULL,                       -- az eredeti kép URL-je
    file_path  TEXT NOT NULL,                       -- data/persons-hoz képest relatív útvonal
    width      INTEGER,                             -- pixelben, NULL, ha a kép nem dekódolható
    height     INTEGER,
    source     TEXT NOT NULL DEFAULT 'wikipedia',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (person_id, url)
);

CREATE INDEX IF NOT EXISTS person_images_person_idx ON person_images (person_id);

-- Elasticsearch (make index): az utolsó sikeres indexelés ideje; ha a cikket azóta újra feldolgoztuk
-- (parsed_at későbbi), újra indexeljük
ALTER TABLE articles ADD COLUMN IF NOT EXISTS es_indexed_at TIMESTAMPTZ;
ALTER TABLE articles ADD COLUMN IF NOT EXISTS es_error TEXT;  -- NULL, ha az utolsó indexelés sikeres volt

-- A hasonló cikkek keresésének ideje (make similar); ha a cikket azóta újraindexeltük, újra keressük
ALTER TABLE articles ADD COLUMN IF NOT EXISTS similar_at TIMESTAMPTZ;

-- Két cikk hasonlósága: az Elasticsearch more_like_this pontszáma, amikor az article_id cikkhez keresünk hasonlót
-- (a megjelenésük legfeljebb SIMILARITY_WINDOW_DAYS napra van egymástól). A pontszám nem szimmetrikus,
-- ezért egy cikkpár mindkét irányban szerepelhet.
CREATE TABLE IF NOT EXISTS article_similarities (
    article_id         BIGINT NOT NULL REFERENCES articles (id) ON DELETE CASCADE,
    similar_article_id BIGINT NOT NULL REFERENCES articles (id) ON DELETE CASCADE,
    score              REAL NOT NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (article_id, similar_article_id),
    CHECK (article_id <> similar_article_id)
);

CREATE INDEX IF NOT EXISTS article_similarities_similar_idx ON article_similarities (similar_article_id);
