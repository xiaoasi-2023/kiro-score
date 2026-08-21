from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - Docker/Compose can inject variables directly.
    load_dotenv = None


def _as_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _as_int(name: str, default: int) -> int:
    value = os.getenv(name)
    return int(value) if value not in (None, "") else default


@dataclass(frozen=True, slots=True)
class Settings:
    app_name: str
    environment: str
    app_enabled: bool
    log_level: str
    database_url: str
    data_encryption_key: str
    session_secret: str
    session_ttl_seconds: int
    session_cookie_name: str
    admin_session_cookie_name: str
    cookie_secure: bool
    cookie_domain: str | None
    user_registration_enabled: bool
    redemption_max_quantity_per_order: int
    user_max_queued_orders: int
    inventory_snapshot_stale_seconds: int
    admin_username: str
    admin_password_hash: str | None
    admin_password: str | None
    upstream_base_url: str
    upstream_customer_email: str
    upstream_customer_password: str
    upstream_preview_timeout_seconds: float
    upstream_claim_timeout_seconds: float
    upstream_stock_auto_refresh_enabled: bool
    upstream_stock_cache_seconds: int
    queue_worker_enabled: bool
    queue_poll_interval_seconds: float
    queue_advisory_lock_key: int
    queue_lease_seconds: int
    queue_heartbeat_seconds: int
    queue_pause_on_unknown: bool
    admin_static_dir: str

    @property
    def is_production(self) -> bool:
        return self.environment.lower() == "production"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    if load_dotenv is not None:
        load_dotenv(override=False)
    return Settings(
        app_name=os.getenv("APP_NAME", "kiro-score"),
        environment=os.getenv("APP_ENV", "development"),
        app_enabled=_as_bool("APP_ENABLED", True),
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        database_url=os.getenv("DATABASE_URL", "sqlite:///./kiro-score.db"),
        data_encryption_key=os.getenv("DATA_ENCRYPTION_KEY", "development-data-encryption-key-change-me"),
        session_secret=os.getenv("SESSION_SECRET", "development-session-secret-change-me"),
        session_ttl_seconds=_as_int("SESSION_TTL_SECONDS", 28_800),
        session_cookie_name=os.getenv("SESSION_COOKIE_NAME", "kiro_session"),
        admin_session_cookie_name=os.getenv("ADMIN_SESSION_COOKIE_NAME", "kiro_admin_session"),
        cookie_secure=_as_bool("COOKIE_SECURE", True),
        cookie_domain=os.getenv("COOKIE_DOMAIN") or None,
        user_registration_enabled=_as_bool("USER_REGISTRATION_ENABLED", True),
        redemption_max_quantity_per_order=_as_int("REDEMPTION_MAX_QUANTITY_PER_ORDER", 50),
        user_max_queued_orders=_as_int("USER_MAX_QUEUED_ORDERS", 5),
        inventory_snapshot_stale_seconds=_as_int("INVENTORY_SNAPSHOT_STALE_SECONDS", 90),
        admin_username=os.getenv("ADMIN_USERNAME", "admin"),
        admin_password_hash=os.getenv("ADMIN_PASSWORD_HASH") or None,
        admin_password=os.getenv("ADMIN_PASSWORD") or None,
        upstream_base_url=os.getenv("UPSTREAM_BASE_URL", "https://kiro.ylfc123.com").rstrip("/"),
        upstream_customer_email=os.getenv("UPSTREAM_CUSTOMER_EMAIL", ""),
        upstream_customer_password=os.getenv("UPSTREAM_CUSTOMER_PASSWORD", ""),
        upstream_preview_timeout_seconds=float(os.getenv("UPSTREAM_PREVIEW_TIMEOUT_SECONDS", "10")),
        upstream_claim_timeout_seconds=float(os.getenv("UPSTREAM_CLAIM_TIMEOUT_SECONDS", "60")),
        upstream_stock_auto_refresh_enabled=_as_bool("UPSTREAM_STOCK_AUTO_REFRESH_ENABLED", False),
        upstream_stock_cache_seconds=_as_int("UPSTREAM_STOCK_CACHE_SECONDS", 30),
        queue_worker_enabled=_as_bool("QUEUE_WORKER_ENABLED", True),
        queue_poll_interval_seconds=float(os.getenv("QUEUE_POLL_INTERVAL_SECONDS", "1")),
        queue_advisory_lock_key=_as_int("QUEUE_ADVISORY_LOCK_KEY", 8_112_026_0821),
        queue_lease_seconds=_as_int("QUEUE_LEASE_SECONDS", 90),
        queue_heartbeat_seconds=_as_int("QUEUE_HEARTBEAT_SECONDS", 10),
        queue_pause_on_unknown=_as_bool("QUEUE_PAUSE_ON_UNKNOWN", True),
        admin_static_dir=os.getenv("ADMIN_STATIC_DIR", "admin-web/dist"),
    )
