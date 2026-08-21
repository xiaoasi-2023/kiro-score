from __future__ import annotations

import os
import socket
import uuid

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.redemption.crypto import AccountPayloadCipher
from app.redemption.locks import PostgresAdvisoryLock
from app.redemption.store import SQLAlchemyRedemptionStore
from app.redemption.worker import RedemptionWorker
from app.supplier import KiroSupplierClient


def create_redemption_worker(
    *,
    settings: Settings,
    engine: Engine,
    session_factory: sessionmaker[Session],
    worker_id: str | None = None,
) -> RedemptionWorker:
    """Wire the production supplier, encrypted store and PostgreSQL lock."""
    supplier = KiroSupplierClient(
        base_url=settings.upstream_base_url,
        email=settings.upstream_customer_email,
        password=settings.upstream_customer_password,
        preview_timeout=settings.upstream_preview_timeout_seconds,
        claim_timeout=settings.upstream_claim_timeout_seconds,
    )
    cipher = AccountPayloadCipher(settings.data_encryption_key)
    store = SQLAlchemyRedemptionStore(session_factory, encrypt_payload=cipher.encrypt)
    identity = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:12]}"
    return RedemptionWorker(
        worker_id=identity,
        supplier=supplier,
        store=store,
        lock_factory=lambda: PostgresAdvisoryLock(
            engine,
            settings.queue_advisory_lock_key,
        ),
        lease_seconds=settings.queue_lease_seconds,
        heartbeat_seconds=settings.queue_heartbeat_seconds,
        idle_seconds=settings.queue_poll_interval_seconds,
    )
