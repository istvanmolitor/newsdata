import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://newsdata:newsdata@localhost:5432/newsdata")
HTML_DIR = Path(os.environ.get("HTML_DIR", PROJECT_ROOT / "data" / "html"))
FACES_DIR = Path(os.environ.get("FACES_DIR", PROJECT_ROOT / "data" / "faces"))  # kivágott arcképek
PERSON_IMAGES_DIR = Path(os.environ.get("PERSON_IMAGES_DIR", PROJECT_ROOT / "data" / "persons"))  # személyek képei
MODELS_DIR = Path(os.environ.get("MODELS_DIR", PROJECT_ROOT / "data" / "models"))  # letöltött modellek

ES_URL = os.environ.get("ES_URL", "http://localhost:9200")  # Elasticsearch
ES_INDEX = os.environ.get("ES_INDEX", "articles")
SIMILARITY_WINDOW_DAYS = int(os.environ.get("SIMILARITY_WINDOW_DAYS", "7"))  # ± ennyi napon belül hasonlítunk
SIMILARITY_MAX = int(os.environ.get("SIMILARITY_MAX", "20"))  # cikkenként legfeljebb ennyi hasonló cikk
SIMILARITY_MIN_SCORE = float(os.environ.get("SIMILARITY_MIN_SCORE", "10"))  # ennél kisebb pontszám nem számít

TIMEOUT = 5  # másodperc
IMAGE_TIMEOUT = 15  # képletöltés, másodperc
MAX_IMAGE_BYTES = 20 * 1024 * 1024
FACE_SCORE_THRESHOLD = float(os.environ.get("FACE_SCORE_THRESHOLD", "0.8"))  # ennél gyengébb találat nem arc
FACE_MIN_SIZE = 32  # pixel, az ennél kisebb arcokat (háttérben álló tömeg stb.) nem vesszük figyelembe
NLP_MODEL = os.environ.get("NLP_MODEL", "hu_core_news_md")  # HuSpaCy modell (pip csomag), lásd make install-nlp
MAX_ATTEMPTS = 3  # ennyi sikertelen próbálkozás után a linket nem próbáljuk újra
WIKI_LANG = os.environ.get("WIKI_LANG", "hu")  # ezen a nyelvi változaton keressük a személyeket
# A Wikimedia API-k leíró User-Agentet várnak (a böngészőnek álcázott kéréseket korlátozhatják)
WIKI_USER_AGENT = "newsdata/1.0 (news archive; python-urllib)"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"

# A frontend fejlesztői szervere (Vite), ha nem a proxyn keresztül hívja az API-t
CORS_ORIGINS = [o for o in os.environ.get("CORS_ORIGINS", "http://localhost:5173").split(",") if o]
