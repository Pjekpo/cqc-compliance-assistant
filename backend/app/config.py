"""Settings, read from environment variables (or backend/.env)."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Database: MongoDB Atlas connection string (Connect > Drivers). The default is the
    # Atlas Local Docker container used for development, tests and CI.
    mongodb_uri: str = "mongodb://localhost:27017/?directConnection=true"
    mongodb_db: str = "cqc_assistant"

    # Models. LLM_PROVIDER=fake runs everything offline (tests, CI without a key).
    llm_provider: str = "openai"
    openai_api_key: str | None = None
    chat_model: str = "gpt-4o-mini"
    embedding_model: str = "text-embedding-3-small"
    chat_temperature: float | None = 0.0
    max_answer_tokens: int = 450

    # Retrieval and refusal
    top_k: int = 6
    min_similarity: float | None = None  # None = provider default (see providers.DEFAULT_MIN_SIMILARITY)
    min_hits: int = 1

    # API protection
    allowed_origins: str = "http://localhost:3000"
    rate_limit_per_minute: int = 10
    daily_budget_usd: float = 2.0
    trusted_proxy_hops: int = 0  # set to 1 behind Render/Vercel so X-Forwarded-For is read safely
    max_question_chars: int = 600

    # Monitoring
    log_requests: bool = True

    @property
    def origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
