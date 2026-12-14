"""Environment config. Values come from .env (gitignored) or the process env."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path = ROOT / ".env") -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


@dataclass(frozen=True)
class Config:
    api_url: str
    token: str
    db_path: Path

    @property
    def ws_url(self) -> str:
        return self.api_url.replace("https://", "wss://").replace("http://", "ws://")


def load() -> Config:
    _load_dotenv()
    url = os.environ.get("SPACERACE_API_URL", "https://space-race.durableintel.com").rstrip("/")
    token = os.environ.get("SPACERACE_API_TOKEN", "")
    if not token.startswith("sr-"):
        raise SystemExit("SPACERACE_API_TOKEN missing; put it in .env (see AGENTS.md)")
    db = Path(os.environ.get("SP_DB", ROOT / "data" / "ground.db"))
    db.parent.mkdir(parents=True, exist_ok=True)
    return Config(url, token, db)
