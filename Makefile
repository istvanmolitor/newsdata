.DEFAULT_GOAL := help
SHELL := /bin/bash

PYTHON   ?= python3
VENV     := .venv
VPY      := $(abspath $(VENV))/bin/python
API_PORT ?= 8000
WEB_PORT ?= 5173
NLP_MODEL         ?= hu_core_news_md
NLP_MODEL_VERSION ?= 3.8.1
NLP_MODEL_WHEEL   := data/models/$(NLP_MODEL)-$(NLP_MODEL_VERSION)-py3-none-any.whl

.PHONY: help install install-backend install-frontend install-nlp db db-stop db-logs start \
        backend frontend dev build clean add download save feed-add feeds \
        parse reclassify faces nlp persons wiki index similar parsers es es-stop

help: ## Elérhető parancsok listája
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

# --- Telepítés ---------------------------------------------------------------

install: install-backend install-frontend install-nlp ## Minden függőség telepítése

$(VENV)/bin/python:
	$(PYTHON) -m venv $(VENV)

install-backend: $(VENV)/bin/python ## Python virtualenv és csomagok
	$(VPY) -m pip install -q --upgrade pip
	$(VPY) -m pip install -q -r backend/requirements.txt

install-nlp: install-backend ## A HuSpaCy modell telepítése (alapból hu_core_news_md, NLP_MODEL=hu_core_news_lg)
	@if $(VPY) -c "import $(NLP_MODEL), sys; sys.exit($(NLP_MODEL).__version__ != '$(NLP_MODEL_VERSION)')" 2>/dev/null; then \
		echo "$(NLP_MODEL) $(NLP_MODEL_VERSION) már telepítve"; \
	else \
		mkdir -p data/models && \
		curl -fL --progress-bar -o $(NLP_MODEL_WHEEL).part \
			https://huggingface.co/huspacy/$(NLP_MODEL)/resolve/v$(NLP_MODEL_VERSION)/$(NLP_MODEL)-any-py3-none-any.whl && \
		mv $(NLP_MODEL_WHEEL).part $(NLP_MODEL_WHEEL) && \
		$(VPY) -m pip install -q $(NLP_MODEL_WHEEL) && rm $(NLP_MODEL_WHEEL); \
	fi

install-frontend: ## npm csomagok
	cd frontend && npm install --no-audit --no-fund

# --- Adatbázis ---------------------------------------------------------------

db: ## Postgres indítása (docker compose), megvárja, amíg elérhető
	docker compose up -d --wait db

es: ## Elasticsearch indítása (docker compose), megvárja, amíg elérhető
	docker compose up -d --wait es

es-stop: ## Elasticsearch leállítása
	docker compose stop es

db-stop: ## Postgres leállítása
	docker compose stop db

db-logs: ## Postgres naplója
	docker compose logs -f db

# --- Futtatás ----------------------------------------------------------------

backend: ## Csak a backend (alapból http://localhost:8000/docs)
	cd backend && $(VPY) -m uvicorn newsdata.api:app --reload --port $(API_PORT)

frontend: ## Csak a frontend dev szerver (alapból http://localhost:5173)
	cd frontend && API_URL=http://localhost:$(API_PORT) npx vite --port $(WEB_PORT)

start: dev ## Ugyanaz, mint a make dev

dev: db es ## Adatbázis + Elasticsearch + backend + frontend egyszerre, kiírja a linket (Ctrl+C leállítja)
	@for port in $(API_PORT) $(WEB_PORT); do \
		if (exec 3<>/dev/tcp/127.0.0.1/$$port) 2>/dev/null; then \
			echo "HIBA: a $$port port foglalt. Állítsd le az ott futó programot, vagy adj meg másikat (API_PORT=..., WEB_PORT=...)."; \
			exit 1; \
		fi; \
	done
	@trap 'kill 0' EXIT; \
	$(MAKE) --no-print-directory backend > >(sed -u 's/^/[backend]  /') 2>&1 & \
	$(MAKE) --no-print-directory frontend > >(sed -u 's/^/[frontend] /') 2>&1 & \
	for i in $$(seq 60); do \
		curl -sf -o /dev/null http://localhost:$(API_PORT)/api/domains \
			&& curl -sf -o /dev/null http://localhost:$(WEB_PORT)/ && break; \
		sleep 0.5; \
	done; \
	echo; \
	echo "=================================================="; \
	echo "  Alkalmazás:  http://localhost:$(WEB_PORT)"; \
	echo "  API docs:    http://localhost:$(API_PORT)/docs"; \
	echo "  Leállítás:   Ctrl+C"; \
	echo "=================================================="; \
	echo; \
	wait

build: ## Frontend production build (frontend/dist)
	cd frontend && npx vite build

clean: ## Virtualenv, node_modules és build törlése
	rm -rf $(VENV) frontend/node_modules frontend/dist
	find backend -name __pycache__ -type d -prune -exec rm -rf {} +

# --- CLI ---------------------------------------------------------------------

add: ## Linkek felvétele: make add URLS="https://..." vagy make add FILE=linkek.txt [TYPE=article]
	cd backend && $(VPY) -m newsdata.cli add $(URLS) $(if $(FILE),-f $(abspath $(FILE))) $(if $(TYPE),-t $(TYPE))

download: ## Várakozó linkek letöltése: make download LIMIT=100
	cd backend && $(VPY) -m newsdata.cli download $(or $(LIMIT),100)

save: ## Egy oldal azonnali letöltése: make save URL=https://...
	cd backend && $(VPY) -m newsdata.cli save $(URL)

feed-add: ## RSS csatorna regisztrálása: make feed-add DOMAIN=index.hu URL=https://index.hu/24ora/rss/
	cd backend && $(VPY) -m newsdata.cli feed-add $(DOMAIN) $(URL)

feeds: ## Csatornák lekérése, új linkek felvétele: make feeds [DOMAIN=index.hu] [DOWNLOAD=1]
	cd backend && $(VPY) -m newsdata.cli feeds $(if $(DOMAIN),-d $(DOMAIN)) $(if $(DOWNLOAD),--download)

parse: ## Letöltött cikkek feldolgozása: make parse [LIMIT=1000] [DOMAIN=index.hu] [REPARSE=1]
	cd backend && $(VPY) -m newsdata.cli parse $(or $(LIMIT),1000) $(if $(DOMAIN),-d $(DOMAIN)) $(if $(REPARSE),--reparse)

reclassify: ## A page típusú linkek típusának újbóli megállapítása: make reclassify [DOMAIN=index.hu]
	cd backend && $(VPY) -m newsdata.cli reclassify $(if $(DOMAIN),-d $(DOMAIN))

faces: ## Arcfelismerés a cikkek képein: make faces [LIMIT=1000] [DOMAIN=index.hu] [RECHECK=1]
	cd backend && $(VPY) -m newsdata.cli faces $(or $(LIMIT),1000) $(if $(DOMAIN),-d $(DOMAIN)) $(if $(RECHECK),--recheck)

nlp: ## A magyar cikkek nyelvi elemzése (HuSpaCy): make nlp [LIMIT=1000] [DOMAIN=index.hu] [REANALYZE=1]
	cd backend && $(VPY) -m newsdata.cli nlp $(or $(LIMIT),1000) $(if $(DOMAIN),-d $(DOMAIN)) $(if $(REANALYZE),--reanalyze)

persons: ## Az elemzett cikkek személyeinek felvétele: make persons [LIMIT=10000] [DOMAIN=index.hu] [REBUILD=1]
	cd backend && $(VPY) -m newsdata.cli persons $(or $(LIMIT),10000) $(if $(DOMAIN),-d $(DOMAIN)) $(if $(REBUILD),--rebuild)

wiki: ## A személyek Wikipédia-szócikke (link + kép): make wiki [LIMIT=1000] [RECHECK=1] [DOWNLOAD=1]
	cd backend && $(VPY) -m newsdata.cli wiki $(or $(LIMIT),1000) $(if $(RECHECK),--recheck) $(if $(DOWNLOAD),--download)

index: ## A cikkek indexelése az Elasticsearch-ben: make index [DOMAIN=index.hu] [REINDEX=1] [RECREATE=1]
	cd backend && $(VPY) -m newsdata.cli index $(or $(LIMIT),100000) $(if $(DOMAIN),-d $(DOMAIN)) $(if $(REINDEX),--reindex) $(if $(RECREATE),--recreate)

similar: ## Hasonló cikkek (± 1 hét) mentése az article_similarities táblába: make similar [LIMIT=10000] [DOMAIN=index.hu] [RECOMPUTE=1]
	cd backend && $(VPY) -m newsdata.cli similar $(or $(LIMIT),10000) $(if $(DOMAIN),-d $(DOMAIN)) $(if $(RECOMPUTE),--recompute)

parsers: ## A regisztrált domain parserek listája
	cd backend && $(VPY) -m newsdata.cli parsers
