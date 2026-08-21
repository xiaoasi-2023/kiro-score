from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Protocol

from app.supplier import (
    ClaimResult,
    KiroSupplierClient,
    PreviewResult,
    SupplierError,
    SupplierRejectedError,
    SupplierUncertainError,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class WorkItem:
    order_id: int
    user_id: int
    requested_quantity: int
    frozen_points: int


class RedemptionStore(Protocol):
    async def take_next(self, *, worker_id: str, lease: timedelta) -> WorkItem | None: ...

    async def heartbeat(self, order_id: int, *, lease: timedelta) -> None: ...

    async def record_preview(self, preview: PreviewResult) -> None: ...

    async def complete(
        self,
        item: WorkItem,
        *,
        preview: PreviewResult,
        result: ClaimResult,
    ) -> None: ...

    async def fail(self, item: WorkItem, *, code: str, message: str) -> None: ...

    async def mark_unknown(self, item: WorkItem, *, code: str, message: str) -> None: ...


class AdvisoryLock(Protocol):
    async def __aenter__(self) -> bool: ...

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None: ...


class RedemptionWorker:
    """Consumes the persistent FIFO while holding the global supplier lock."""

    def __init__(
        self,
        *,
        worker_id: str,
        supplier: KiroSupplierClient,
        store: RedemptionStore,
        lock_factory: Callable[[], AdvisoryLock],
        lease_seconds: float = 90.0,
        heartbeat_seconds: float = 15.0,
        idle_seconds: float = 1.0,
    ) -> None:
        if lease_seconds <= 0 or heartbeat_seconds <= 0 or idle_seconds <= 0:
            raise ValueError("worker timing values must be positive")
        if heartbeat_seconds >= lease_seconds:
            raise ValueError("heartbeat interval must be shorter than the lease")
        self._worker_id = worker_id
        self._supplier = supplier
        self._store = store
        self._lock_factory = lock_factory
        self._lease = timedelta(seconds=lease_seconds)
        self._heartbeat_seconds = heartbeat_seconds
        self._idle_seconds = idle_seconds
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()

    async def aclose(self) -> None:
        await self._supplier.aclose()

    async def run_forever(self) -> None:
        while not self._stop.is_set():
            try:
                processed = await self.run_once()
            except Exception:
                logger.exception("redemption worker iteration failed")
                processed = False
            if not processed:
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=self._idle_seconds)
                except TimeoutError:
                    pass

    async def run_once(self) -> bool:
        async with self._lock_factory() as acquired:
            if not acquired:
                return False

            item = await self._store.take_next(worker_id=self._worker_id, lease=self._lease)
            if item is None:
                return False

            try:
                preview = await self._supplier.preview()
            except SupplierError as exc:
                await self._store.fail(
                    item,
                    code="UPSTREAM_PREVIEW_FAILED",
                    message=str(exc),
                )
                return True
            except Exception:
                logger.exception("unexpected error while previewing supplier inventory")
                await self._store.fail(
                    item,
                    code="UPSTREAM_PREVIEW_INTERNAL_ERROR",
                    message="上游库存检查失败",
                )
                return True

            try:
                await self._store.record_preview(preview)
            except Exception:
                logger.exception("failed to persist supplier inventory preview")
                await self._store.fail(
                    item,
                    code="LOCAL_PREVIEW_PERSIST_FAILED",
                    message="库存快照写入失败，未调用上游兑换",
                )
                return True
            if preview.max_quantity < item.requested_quantity:
                await self._store.fail(
                    item,
                    code="UPSTREAM_INSUFFICIENT_STOCK",
                    message="上游当前可兑换库存不足",
                )
                return True

            try:
                result = await self._claim_with_heartbeat(item)
            except SupplierRejectedError as exc:
                await self._store.fail(item, code=exc.code, message=str(exc))
                return True
            except SupplierUncertainError as exc:
                await self._store.mark_unknown(item, code=exc.code, message=str(exc))
                return True
            except SupplierError as exc:
                # Any transport/protocol error after claim starts is conservative:
                # the next order must not run until an administrator verifies it.
                await self._store.mark_unknown(item, code=exc.code, message=str(exc))
                return True
            except Exception:
                logger.exception("unexpected exception after supplier claim started")
                await self._store.mark_unknown(
                    item,
                    code="UPSTREAM_CLAIM_INTERNAL_ERROR",
                    message="上游兑换结果无法确认",
                )
                return True

            if result.delivered_quantity == 0:
                await self._store.fail(
                    item,
                    code="UPSTREAM_ZERO_DELIVERY",
                    message="上游未交付任何账号",
                )
                return True

            try:
                await self._store.complete(item, preview=preview, result=result)
            except Exception:
                logger.exception("supplier claim succeeded but local settlement failed")
                try:
                    await self._store.mark_unknown(
                        item,
                        code="LOCAL_SETTLEMENT_FAILED",
                        message="已收到上游结果，但本地结算失败",
                    )
                except Exception:
                    logger.exception("failed to persist UNKNOWN state after settlement failure")
                return True
            return True

    async def _claim_with_heartbeat(self, item: WorkItem) -> ClaimResult:
        claim_task = asyncio.create_task(self._supplier.claim(item.requested_quantity))
        try:
            while True:
                done, _ = await asyncio.wait(
                    {claim_task},
                    timeout=self._heartbeat_seconds,
                )
                if claim_task in done:
                    return await claim_task
                await self._store.heartbeat(item.order_id, lease=self._lease)
        except BaseException:
            if not claim_task.done():
                claim_task.cancel()
            raise
