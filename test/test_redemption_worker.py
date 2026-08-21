from __future__ import annotations

import asyncio
import os
from collections import deque
from contextlib import AbstractAsyncContextManager
from datetime import datetime, timedelta, timezone

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import DeliveredAccount, PointAccount, PointLedger, RedemptionOrder, SupplierState, User
from app.redemption.store import SQLAlchemyRedemptionStore
from app.redemption.worker import RedemptionWorker, WorkItem
from app.supplier import ClaimResult, PreviewResult, SupplierUncertainError


class TryLock(AbstractAsyncContextManager[bool]):
    def __init__(self, lock: asyncio.Lock) -> None:
        self._lock = lock
        self._acquired = False

    async def __aenter__(self) -> bool:
        if self._lock.locked():
            return False
        await self._lock.acquire()
        self._acquired = True
        return True

    async def __aexit__(self, *_: object) -> None:
        if self._acquired:
            self._lock.release()


class FakeStore:
    def __init__(self, items: list[WorkItem]) -> None:
        self.items = deque(items)
        self.completed: list[int] = []
        self.failed: list[int] = []
        self.unknown: list[int] = []
        self.paused = False

    async def take_next(self, *, worker_id: str, lease: timedelta) -> WorkItem | None:
        del worker_id, lease
        if self.paused or not self.items:
            return None
        return self.items.popleft()

    async def heartbeat(self, order_id: int, *, lease: timedelta) -> None:
        del order_id, lease

    async def record_preview(self, preview: PreviewResult) -> None:
        del preview

    async def complete(
        self,
        item: WorkItem,
        *,
        preview: PreviewResult,
        result: ClaimResult,
    ) -> None:
        del preview, result
        self.completed.append(item.order_id)

    async def fail(self, item: WorkItem, *, code: str, message: str) -> None:
        del code, message
        self.failed.append(item.order_id)

    async def mark_unknown(self, item: WorkItem, *, code: str, message: str) -> None:
        del code, message
        self.unknown.append(item.order_id)
        self.paused = True


class MeasuringSupplier:
    def __init__(self, *, uncertain_order: int | None = None) -> None:
        self.concurrent_claims = 0
        self.max_concurrent_claims = 0
        self.claimed_quantities: list[int] = []
        self.uncertain_order = uncertain_order

    async def preview(self) -> PreviewResult:
        return PreviewResult("CUS-1", "service@example.com", 1000, 1000, 1000)

    async def claim(self, quantity: int) -> ClaimResult:
        self.concurrent_claims += 1
        self.max_concurrent_claims = max(self.max_concurrent_claims, self.concurrent_claims)
        self.claimed_quantities.append(quantity)
        try:
            await asyncio.sleep(0.01)
            if self.uncertain_order == len(self.claimed_quantities):
                raise SupplierUncertainError("结果待核查")
            return ClaimResult(
                accounts=tuple(
                    {"email": f"account-{len(self.claimed_quantities)}-{index}@example.com"}
                    for index in range(quantity)
                ),
                customer={"customerId": "CUS-1"},
                transaction={"id": f"TX-{len(self.claimed_quantities)}"},
                transaction_id=f"TX-{len(self.claimed_quantities)}",
            )
        finally:
            self.concurrent_claims -= 1


async def _drain(workers: list[RedemptionWorker], store: FakeStore) -> None:
    tasks = [asyncio.create_task(worker.run_forever()) for worker in workers]
    try:
        for _ in range(500):
            if not store.items:
                await asyncio.sleep(0.03)
                return
            await asyncio.sleep(0.002)
        raise AssertionError("workers did not drain queue")
    finally:
        for worker in workers:
            worker.stop()
        await asyncio.gather(*tasks)


def test_multiple_workers_keep_supplier_claim_globally_serial() -> None:
    async def scenario() -> None:
        store = FakeStore(
            [WorkItem(index, index, 1, 1) for index in range(1, 21)]
        )
        supplier = MeasuringSupplier()
        lock = asyncio.Lock()
        workers = [
            RedemptionWorker(
                worker_id=f"worker-{index}",
                supplier=supplier,  # type: ignore[arg-type]
                store=store,
                lock_factory=lambda: TryLock(lock),
                heartbeat_seconds=0.005,
                lease_seconds=1,
                idle_seconds=0.001,
            )
            for index in range(4)
        ]
        await _drain(workers, store)
        assert supplier.max_concurrent_claims == 1
        assert store.completed == list(range(1, 21))

    asyncio.run(scenario())


def test_uncertain_claim_pauses_queue_and_keeps_following_order_queued() -> None:
    async def scenario() -> None:
        store = FakeStore([WorkItem(1, 1, 1, 1), WorkItem(2, 2, 1, 1)])
        supplier = MeasuringSupplier(uncertain_order=1)
        lock = asyncio.Lock()
        worker = RedemptionWorker(
            worker_id="worker-1",
            supplier=supplier,  # type: ignore[arg-type]
            store=store,
            lock_factory=lambda: TryLock(lock),
            heartbeat_seconds=0.005,
            lease_seconds=1,
            idle_seconds=0.001,
        )

        assert await worker.run_once() is True
        assert await worker.run_once() is False
        assert store.unknown == [1]
        assert [item.order_id for item in store.items] == [2]
        assert len(supplier.claimed_quantities) == 1

    asyncio.run(scenario())


def _database() -> tuple[sessionmaker[Session], object]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    return factory, engine


def test_sqlalchemy_store_settles_partial_delivery_and_refunds_unused_points() -> None:
    async def scenario() -> None:
        factory, engine = _database()
        try:
            with factory.begin() as session:
                user = User(username="queue-user", password_hash="hash")
                session.add(user)
                session.flush()
                session.add(PointAccount(user_id=user.id, available_balance=0, frozen_balance=2))
                session.add(SupplierState(id=1, reserved_quantity=2))
                session.add(
                    RedemptionOrder(
                        order_no="R-1",
                        user_id=user.id,
                        idempotency_key="key-1",
                        requested_quantity=2,
                        frozen_points=2,
                        status="QUEUED",
                        queue_sequence=1,
                    )
                )

            store = SQLAlchemyRedemptionStore(
                factory,
                encrypt_payload=lambda plaintext: b"encrypted:" + plaintext,
            )
            item = await store.take_next(worker_id="worker-1", lease=timedelta(seconds=30))
            assert item is not None
            preview = PreviewResult("CUS-1", "service@example.com", 10, 10, 10)
            await store.complete(
                item,
                preview=preview,
                result=ClaimResult(
                    accounts=({"email": "delivered@example.com", "password": "p"},),
                    customer={"customerId": "CUS-1", "balance": 9, "availableStock": 9},
                    transaction={"id": "TX-1"},
                    transaction_id="TX-1",
                ),
            )

            with factory() as session:
                order = session.scalar(select(RedemptionOrder).where(RedemptionOrder.order_no == "R-1"))
                assert order is not None
                account = session.get(PointAccount, order.user_id)
                state = session.get(SupplierState, 1)
                delivered = session.scalars(select(DeliveredAccount)).all()
                ledger = session.scalars(
                    select(PointLedger).order_by(PointLedger.id.asc())
                ).all()
                assert order.status == "PARTIAL_SUCCESS"
                assert order.delivered_quantity == 1
                assert order.charged_points == 1
                assert account is not None
                assert (account.available_balance, account.frozen_balance) == (1, 0)
                assert state is not None and state.reserved_quantity == 0
                assert [entry.type for entry in ledger] == ["REDEEM_CHARGE", "REDEEM_REFUND"]
                assert len(delivered) == 1
                assert delivered[0].encrypted_payload.startswith(b"encrypted:")
        finally:
            engine.dispose()  # type: ignore[union-attr]

    asyncio.run(scenario())


def test_sqlalchemy_store_turns_expired_processing_order_unknown_and_pauses() -> None:
    async def scenario() -> None:
        factory, engine = _database()
        try:
            with factory.begin() as session:
                user = User(username="stale-user", password_hash="hash")
                session.add(user)
                session.flush()
                session.add(PointAccount(user_id=user.id, available_balance=0, frozen_balance=2))
                session.add(SupplierState(id=1, reserved_quantity=2))
                session.add_all(
                    [
                        RedemptionOrder(
                            order_no="R-stale",
                            user_id=user.id,
                            idempotency_key="key-stale",
                            requested_quantity=1,
                            frozen_points=1,
                            status="PROCESSING",
                            queue_sequence=1,
                            lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
                        ),
                        RedemptionOrder(
                            order_no="R-next",
                            user_id=user.id,
                            idempotency_key="key-next",
                            requested_quantity=1,
                            frozen_points=1,
                            status="QUEUED",
                            queue_sequence=2,
                        ),
                    ]
                )

            store = SQLAlchemyRedemptionStore(factory, encrypt_payload=lambda value: value)
            assert await store.take_next(worker_id="worker-2", lease=timedelta(seconds=30)) is None

            with factory() as session:
                stale = session.scalar(
                    select(RedemptionOrder).where(RedemptionOrder.order_no == "R-stale")
                )
                queued = session.scalar(
                    select(RedemptionOrder).where(RedemptionOrder.order_no == "R-next")
                )
                state = session.get(SupplierState, 1)
                assert stale is not None and stale.status == "UNKNOWN"
                assert queued is not None and queued.status == "QUEUED"
                assert state is not None and state.queue_paused is True
        finally:
            engine.dispose()  # type: ignore[union-attr]

    asyncio.run(scenario())
