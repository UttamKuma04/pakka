"""All configuration, read from the environment or `.env`."""

import os
import re
from functools import lru_cache
from pathlib import Path

from langsmith.anonymizer import create_anonymizer
from langsmith.run_trees import get_cached_client
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    database_url: str = "postgresql://pakka:pakka@127.0.0.1:55433/pakka"
    mongo_url: str = "mongodb://127.0.0.1:57017"
    mongo_db: str = "pakka"

    anthropic_api_key: str = ""
    sarvam_api_key: str = ""
    thinker_model: str = "claude-haiku-5-5"
    talker_model: str = "sarvam-105b-conversations"
    sarvam_base_url: str = "https://api.sarvam.ai/v1"
    typesafe_api_key: str = ""  # empty = Jev is off and Haiku reads every turn
    typesafe_url: str = "https://api.typesafe.ai"
    jev_model: str = "jev-1.16.0"  # pinned: the confidence bars in ai/jev.py were measured on it
    jev_timeout_s: float = 0.8
    think_timeout_s: float = 6.0
    talk_timeout_s: float = 2.5
    embed_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"

    livekit_url: str = ""
    livekit_api_key: str = ""
    livekit_api_secret: str = ""
    voice_agent_name: str = "pakka-voice"

    langsmith_api_key: str = ""
    langsmith_project: str = "pakka"
    langsmith_endpoint: str = "https://api.smith.langchain.com"  # every LangSmith region has its own address

    # Shared secret between Cloudflare / the voice agent and the API. Empty = open (local only).
    api_key: str = ""
    daily_turn_cap: int = 1500
    hold_seconds: int = 180
    silent_after_seconds: int = 240


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    if s.langsmith_api_key:  # LangChain and LangGraph read these from the environment
        os.environ.setdefault("LANGSMITH_TRACING", "true")
        os.environ.setdefault("LANGSMITH_API_KEY", s.langsmith_api_key)
        os.environ.setdefault("LANGSMITH_PROJECT", s.langsmith_project)
        os.environ.setdefault("LANGSMITH_ENDPOINT", s.langsmith_endpoint)
        # Error texts name files on this computer. Traces are shared, so the home folder is cut out before they are sent.
        get_cached_client(anonymizer=create_anonymizer([{"pattern": re.escape(str(Path.home())), "replace": "~"}]))
    return s
