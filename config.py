from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", case_sensitive=False, extra="ignore"
    )

    app_name: str = "vedic-astro-backend"
    app_env: str = "development"
    secret_key: str = Field(..., min_length=32)
    debug: bool = False
    mongodb_uri: str
    mongodb_db_name: str = "vedic_astro"
    openai_api_key: str
    llm_api_key: str = ""
    llm_base_url: str = ""
    # Embeddings use a separate key/URL so they can use OpenAI even when LLM is Groq
    embedding_api_key: str = ""       # defaults to openai_api_key if empty
    embedding_base_url: str = ""      # leave empty for standard OpenAI endpoint
    embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int = 1536
    openai_synthesis_model: str = "gpt-4o"
    openai_classifier_model: str = "gpt-4o-mini"
    openai_reasoning_model: str = "gpt-4o-mini"
    # Mid-chain fallback: same-quality-tier model in a SEPARATE provider quota bucket, tried
    # before degrading to the small reasoning model with a trimmed prompt.
    openai_fallback_model: str = ""
    # Cheap model for auxiliary quality passes (faithfulness addenda, coverage, LLM-judge).
    # Its own quota bucket, so quality gates keep working when the narrator bucket is dry.
    openai_checker_model: str = ""
    # Reasoning effort for gpt-oss-* models on Groq ("low" keeps time-to-first-token snappy).
    gpt_oss_reasoning_effort: str = "low"
    openai_embedding_model: str = "text-embedding-3-small"
    openai_embedding_dimensions: int = 1536
    jina_api_key: str = ""
    prokerala_client_id: str
    prokerala_client_secret: str
    prokerala_token_url: str = "https://api.prokerala.com/token"
    prokerala_base_url: str = "https://api.prokerala.com/v2/astrology"
    max_retrieval_chunks: int = 8
    max_conversation_turns: int = 4
    max_session_summaries: int = 5
    # The narrator models have 128k contexts; this budget is a Groq TPM/latency tuning choice.
    # 6000 leaves room for the depth blocks AND a guaranteed personalization + history floor
    # (the old 4000 silently zeroed conversation history on every substantive reading).
    prompt_token_budget: int = 6000
    # Comma-separated allowed CORS origins. "*" is permitted only without credentials
    # (browsers reject wildcard-with-credentials); pin real origins in production.
    cors_allow_origins: str = "*"

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.cors_allow_origins.split(",") if o.strip()] or ["*"]

    @field_validator("debug", mode="before")
    @classmethod
    def normalize_debug(cls, value):
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"release", "production", "prod"}:
                return False
            if normalized in {"development", "develop", "dev"}:
                return True
        return value


settings = Settings()
