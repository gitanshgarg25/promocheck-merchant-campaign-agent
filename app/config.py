"""Application configuration loaded from environment variables."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


@dataclass(frozen=True)
class Settings:
    """Runtime settings for the FastAPI backend, agent, and Streamlit UI."""

    database_path: Path
    policy_path: Path
    sample_csv_path: Path
    openai_api_key: str
    openai_model: str
    api_base_url: str

    @property
    def llm_configured(self) -> bool:
        """Return True when a non-empty OpenAI API key is configured."""
        return bool(self.openai_api_key and self.openai_api_key.strip())


def _resolve_path(raw_path: str, default_relative: str) -> Path:
    candidate = Path(raw_path or default_relative)
    if not candidate.is_absolute():
        candidate = BASE_DIR / candidate
    return candidate


def get_settings() -> Settings:
    """Read current environment settings (called dynamically to stay test-friendly)."""
    return Settings(
        database_path=_resolve_path(os.getenv("DATABASE_PATH", ""), "data/promocheck.db"),
        policy_path=_resolve_path(os.getenv("POLICY_PATH", ""), "data/policy.json"),
        sample_csv_path=_resolve_path(os.getenv("SAMPLE_CSV_PATH", ""), "data/sample_campaigns.csv"),
        openai_api_key=os.getenv("OPENAI_API_KEY", "").strip(),
        openai_model=os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini",
        api_base_url=os.getenv("API_BASE_URL", "http://localhost:8000").strip() or "http://localhost:8000",
    )
