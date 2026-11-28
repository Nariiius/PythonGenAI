"""Validated application settings.

Every financial setting is a ``Decimal`` and every path is resolved once at
startup.  A hosted model key is deliberately *not* part of the runtime
settings object: only the opt-in evaluation CLI reads it from its own
environment.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Profile = Literal["demo", "verify", "test"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=None,
        env_prefix="",
        case_sensitive=False,
        extra="ignore",
    )

    app_profile: Profile = "demo"
    data_dir: Path = Path("data")
    log_path: Path = Path("logs/app.jsonl")
    db_path: Path | None = None
    secrets_dir: Path | None = None

    demo_gold_price_inr: Decimal = Decimal("7768.00")
    min_purchase_inr: Decimal = Decimal("10.00")
    max_purchase_inr: Decimal = Decimal("200000.00")
    price_ttl_seconds: int = Field(default=300, ge=1, le=300)
    price_timeout_seconds: float = Field(default=2.5, gt=0, le=10)
    simulate_price_outage: bool = False
    # Demo-only: lets a request name a buyer with X-Demo-User instead of a bearer token.
    # Never grants the operator role. Off unless explicitly enabled.
    open_demo_access: bool = False
    sip_proposal_ttl_seconds: int = Field(default=900, ge=60, le=3600)
    retention_days: int = Field(default=30, ge=1, le=365)
    conversation_ttl_hours: int = Field(default=24, ge=1, le=720)

    request_body_limit: int = Field(default=131_072, ge=1024)
    chat_message_limit: int = Field(default=1000, ge=1)
    chat_rate_per_minute: int = Field(default=30, ge=1)
    chat_global_per_minute: int = Field(default=120, ge=1)
    live_rate_per_minute: int = Field(default=10, ge=1)
    live_global_per_hour: int = Field(default=60, ge=1)

    gemini_api_key: SecretStr | None = Field(default=None, repr=False)
    gemini_model: str = "gemini-3.1-flash-lite"
    # Tried in order when the primary model is busy or fails. Comma separated.
    gemini_fallback_models: str = "gemini-3.5-flash-lite,gemini-3.5-flash"
    gemini_prompt_version: str = "chat-answer.v2"
    # The Gemini API rejects client deadlines under 10 seconds.
    gemini_timeout_seconds: float = Field(default=10.0, ge=10, le=30)
    # After this long a second model races the first; the budget caps one whole model call.
    gemini_hedge_seconds: float = Field(default=2.5, gt=0, le=30)
    gemini_total_budget_seconds: float = Field(default=8.0, gt=0, le=60)
    gemini_max_output_tokens: int = Field(default=400, ge=16, le=1024)
    gemini_rate_per_minute: int = Field(default=10, ge=1)
    gemini_global_per_minute: int = Field(default=60, ge=1)

    object_store: Literal["local", "s3"] = "local"
    s3_endpoint: str = "http://127.0.0.1:8333"
    s3_bucket: str = "simplify-documents"
    s3_access_key: str = "local-demo-access"
    s3_secret_key: str = "local-demo-secret"
    s3_region: str = "us-east-1"

    embedding_model: str = "paraphrase-multilingual-MiniLM-L12-v2"
    embedding_model_path: Path | None = None
    embedding_dimension: int = 384
    embedding_version: str = "hash-384-v1"
    document_max_bytes: int = 32_768
    document_quota: int = 20

    source_version: str = "v1"
    schema_version: int = 6
    release_version: str = "0.1.0"

    @field_validator("gemini_api_key", mode="before")
    @classmethod
    def _blank_key_means_unset(cls, value: object) -> object:
        # A bare `GEMINI_API_KEY=` in .env must keep the offline replies, not start Gemini.
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator(
        "demo_gold_price_inr",
        "min_purchase_inr",
        "max_purchase_inr",
    )
    @classmethod
    def _positive_money(cls, value: Decimal) -> Decimal:
        if not value.is_finite() or value <= 0:
            raise ValueError("money settings must be positive and finite")
        return value

    @model_validator(mode="after")
    def _coherent(self) -> Settings:
        if self.max_purchase_inr < self.min_purchase_inr:
            raise ValueError("MAX_PURCHASE_INR must be >= MIN_PURCHASE_INR")
        if self.price_ttl_seconds > 300:
            raise ValueError("PRICE_TTL_SECONDS may not exceed the 300 second lock window")
        if not self.s3_bucket or "/" in self.s3_bucket:
            raise ValueError("S3_BUCKET must be a plain bucket name")
        return self

    @property
    def resolved_db_path(self) -> Path:
        return self.db_path or (self.data_dir / "app.sqlite3")

    @property
    def resolved_secrets_dir(self) -> Path:
        return self.secrets_dir or (self.data_dir / "secrets")

    @property
    def documents_dir(self) -> Path:
        return self.data_dir / "objects"

    def ensure_directories(self) -> None:
        for path in (
            self.data_dir,
            self.resolved_secrets_dir,
            self.documents_dir,
            self.log_path.parent,
            self.resolved_db_path.parent,
        ):
            path.mkdir(parents=True, exist_ok=True)
