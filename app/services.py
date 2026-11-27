"""Application service container.

Built once per process.  Tests replace the price provider, embedder and object
store with fakes through this object.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import Settings
from .domain.clock import Clock, SystemClock
from .infra.auth import load_or_create_secret, seed_demo_callers
from .infra.db import initialize_db, migrate, open_db
from .infra.document_crypto import load_or_create_key
from .infra.embeddings import HashingEmbedder, SentenceTransformerEmbedder
from .infra.logging import EventLogger
from .infra.objects import LocalObjectStore, ObjectReadiness, S3ObjectStore
from .infra.prices import ConfiguredPriceProvider
from .infra.sources import seed_public_sources

MIGRATIONS_DIR = Path(__file__).resolve().parent / "infra" / "migrations"


@dataclass
class AppServices:
    settings: Settings
    clock: Clock
    logger: EventLogger
    connect: Callable[[], sqlite3.Connection]
    secret: bytes
    price_provider: Any = None
    text_generator: Any = None
    embedder: Any = None
    objects: Any = None
    migrations_dir: Path = MIGRATIONS_DIR
    extras: dict[str, Any] = field(default_factory=dict)
    object_readiness: ObjectReadiness = field(default_factory=ObjectReadiness)

    def emit(self, event_type: str, **kwargs: Any) -> dict[str, Any]:
        return self.logger.emit(event_type, **kwargs)


def build_services(
    settings: Settings,
    *,
    clock: Clock | None = None,
    price_provider: Any = None,
    text_generator: Any = None,
    embedder: Any = None,
    objects: Any = None,
) -> AppServices:
    settings.ensure_directories()
    if price_provider is None:
        price_provider = ConfiguredPriceProvider(
            settings.demo_gold_price_inr,
            outage=lambda: settings.simulate_price_outage,
        )
    if text_generator is None and settings.gemini_api_key is not None:
        from .agent.gemini import GeminiFlashTextGenerator

        text_generator = GeminiFlashTextGenerator(
            api_key=settings.gemini_api_key.get_secret_value(),
            model=settings.gemini_model,
            timeout_seconds=settings.gemini_timeout_seconds,
            max_output_tokens=settings.gemini_max_output_tokens,
            fallback_models=tuple(
                name.strip() for name in settings.gemini_fallback_models.split(",") if name.strip()
            ),
            total_budget_seconds=settings.gemini_total_budget_seconds,
            attempt_seconds=settings.gemini_attempt_seconds,
        )
    if objects is None:
        if settings.object_store == "s3":
            objects = S3ObjectStore(
                endpoint_url=settings.s3_endpoint,
                bucket=settings.s3_bucket,
                access_key=settings.s3_access_key,
                secret_key=settings.s3_secret_key,
                region=settings.s3_region,
            )
        else:
            objects = LocalObjectStore(settings.documents_dir)
    document_key = load_or_create_key(settings.resolved_secrets_dir)
    if embedder is None:
        model_path = settings.embedding_model_path
        if model_path is not None and model_path.is_dir():
            embedder = SentenceTransformerEmbedder(
                str(model_path),
                dimension=settings.embedding_dimension,
                version=settings.embedding_version,
            )
        else:
            embedder = HashingEmbedder(settings.embedding_dimension)
    initialize_db(settings.resolved_db_path)

    def connect() -> sqlite3.Connection:
        return open_db(settings.resolved_db_path)

    migrate(connect, MIGRATIONS_DIR)
    seed_demo_callers(connect, settings.resolved_secrets_dir)
    logger = EventLogger(settings.log_path)
    services = AppServices(
        settings=settings,
        clock=clock or SystemClock(),
        logger=logger,
        connect=connect,
        secret=load_or_create_secret(settings.resolved_secrets_dir),
        price_provider=price_provider,
        text_generator=text_generator,
        embedder=embedder,
        objects=objects,
        extras={"document_key": document_key},
    )
    seed_public_sources(services)
    return services
