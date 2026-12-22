import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://newsdata:newsdata@localhost:5432/newsdata")
HTML_DIR = Path(os.environ.get("HTML_DIR", PROJECT_ROOT / "data" / "html"))

TIMEOUT = 5  # másodperc
MAX_ATTEMPTS = 3  # ennyi sikertelen próbálkozás után a linket nem próbáljuk újra
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"

# A frontend fejlesztői szervere (Vite), ha nem a proxyn keresztül hívja az API-t
CORS_ORIGINS = [o for o in os.environ.get("CORS_ORIGINS", "http://localhost:5173").split(",") if o]
