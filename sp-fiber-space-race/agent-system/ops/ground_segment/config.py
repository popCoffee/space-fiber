import os
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent   # ops/
REPO = ROOT.parent
(ROOT / "data").mkdir(exist_ok=True)
_env = REPO / ".env"
if _env.exists():
    for line in _env.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())
API = os.environ["SPACERACE_API_URL"].rstrip("/")
TOKEN = os.environ["SPACERACE_API_TOKEN"]
HEADERS = {"Authorization": f"Bearer {TOKEN}", "X-Spacerace-Source": "daemon"}
DB_PATH = os.environ.get("DB_PATH", str(ROOT / "data" / "ground_segment.db"))
