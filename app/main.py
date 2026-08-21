from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.api.admin import router as admin_router
from app.api.auth import router as auth_router
from app.api.user import router as user_router
from app.config import Settings, get_settings
from app.database import SessionLocal, engine, init_db
from app.models import SupplierState, utcnow
from app.redemption.crypto import AccountPayloadCipher
from app.redemption.locks import PostgresAdvisoryLock
from app.redemption.store import SQLAlchemyRedemptionStore
from app.redemption.worker import RedemptionWorker
from app.supplier import KiroSupplierClient


logger = logging.getLogger("kiro_score")


ERROR_MESSAGES = {
    "AUTH_REQUIRED": "请先登录",
    "INVALID_CREDENTIALS": "账号或密码错误",
    "USER_DISABLED": "账号已被禁用",
    "REGISTRATION_DISABLED": "当前未开放注册",
    "USER_ALREADY_EXISTS": "用户名或邮箱已存在",
    "INVALID_QUANTITY": "兑换数量不正确",
    "INSUFFICIENT_POINTS": "积分余额不足",
    "INVENTORY_UNAVAILABLE": "当前可兑换库存不足",
    "INVENTORY_SNAPSHOT_STALE": "库存信息已过期，请等待刷新",
    "QUEUE_PAUSED": "兑换队列已暂停",
    "USER_QUEUE_LIMIT_REACHED": "排队中的订单数量已达到上限",
    "ORDER_NOT_FOUND": "兑换订单不存在",
    "ORDER_NOT_CANCELLABLE": "当前订单状态不允许取消",
    "ORDER_NOT_DELIVERED": "该订单尚未完成交付",
    "UPSTREAM_NOT_CONFIGURED": "上游服务尚未配置",
    "UPSTREAM_PREVIEW_FAILED": "上游库存查询失败",
}


class InProcessAdvisoryLock:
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
            self._acquired = False
            self._lock.release()


def _save_preview(preview) -> None:
    with SessionLocal.begin() as db:
        state = db.get(SupplierState, 1, with_for_update=True)
        if state is None:
            state = SupplierState(id=1)
            db.add(state)
        state.customer_id = preview.customer_id
        state.upstream_balance = preview.balance
        state.available_stock = preview.available_stock
        state.max_quantity = preview.max_quantity
        state.snapshot_status = "available"
        state.snapshot_at = utcnow()


async def _stock_refresh_loop(
    supplier: KiroSupplierClient,
    settings: Settings,
    stop_event: asyncio.Event,
) -> None:
    while not stop_event.is_set():
        try:
            preview = await supplier.preview()
            await asyncio.to_thread(_save_preview, preview)
        except Exception:
            logger.exception("supplier_stock_refresh_failed")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=settings.upstream_stock_cache_seconds)
        except TimeoutError:
            pass


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or get_settings()
    logging.basicConfig(
        level=getattr(logging, resolved.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    worker: RedemptionWorker | None = None
    supplier: KiroSupplierClient | None = None
    worker_task: asyncio.Task | None = None
    stock_task: asyncio.Task | None = None
    stop_event = asyncio.Event()
    account_cipher = AccountPayloadCipher(resolved.data_encryption_key)

    if resolved.upstream_customer_email and resolved.upstream_customer_password:
        supplier = KiroSupplierClient(
            base_url=resolved.upstream_base_url,
            email=resolved.upstream_customer_email,
            password=resolved.upstream_customer_password,
            preview_timeout=resolved.upstream_preview_timeout_seconds,
            claim_timeout=resolved.upstream_claim_timeout_seconds,
        )

    if supplier is not None and resolved.queue_worker_enabled:
        store = SQLAlchemyRedemptionStore(SessionLocal, encrypt_payload=account_cipher.encrypt)
        if resolved.database_url.startswith("postgresql"):
            lock_factory = lambda: PostgresAdvisoryLock(
                engine,
                resolved.queue_advisory_lock_key,
            )
        else:
            local_lock = asyncio.Lock()
            lock_factory = lambda: InProcessAdvisoryLock(local_lock)
        worker = RedemptionWorker(
            worker_id=f"worker-{uuid.uuid4().hex[:12]}",
            supplier=supplier,
            store=store,
            lock_factory=lock_factory,
            lease_seconds=resolved.queue_lease_seconds,
            heartbeat_seconds=resolved.queue_heartbeat_seconds,
            idle_seconds=resolved.queue_poll_interval_seconds,
        )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        nonlocal worker_task, stock_task
        await asyncio.to_thread(init_db)
        app.state.account_cipher = account_cipher
        app.state.supplier_client = supplier
        if supplier is not None and resolved.upstream_stock_auto_refresh_enabled:
            stock_task = asyncio.create_task(_stock_refresh_loop(supplier, resolved, stop_event))
        if worker is not None:
            worker_task = asyncio.create_task(worker.run_forever())
        try:
            yield
        finally:
            stop_event.set()
            if worker is not None:
                worker.stop()
            tasks = [task for task in (worker_task, stock_task) if task is not None]
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            if supplier is not None:
                await supplier.aclose()

    app = FastAPI(
        title="Kiro Score",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.settings = resolved
    app.state.account_cipher = account_cipher
    app.state.supplier_client = supplier

    @app.exception_handler(HTTPException)
    async def http_error_handler(_request: Request, exc: HTTPException):
        code = str(exc.detail)
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": code, "message": ERROR_MESSAGES.get(code, code), "data": None},
            headers=exc.headers,
        )

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        request_id = (request.headers.get("X-Request-ID") or uuid.uuid4().hex)[:64]
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        return response

    app.include_router(auth_router)
    app.include_router(user_router)
    app.include_router(admin_router)

    @app.get("/healthz")
    def healthz():
        with SessionLocal() as db:
            state = db.get(SupplierState, 1)
        return {
            "ok": True,
            "service": resolved.app_name,
            "database": True,
            "queueWorkerEnabled": worker is not None,
            "stockAutoRefreshEnabled": resolved.upstream_stock_auto_refresh_enabled,
            "queuePaused": bool(state.queue_paused) if state is not None else False,
            "upstreamConfigured": supplier is not None,
        }

    @app.get("/readyz")
    def readyz():
        return {"ok": True, "service": resolved.app_name}

    @app.get("/")
    def root():
        return RedirectResponse(url="/user/")

    static_dir = Path(resolved.admin_static_dir)
    if static_dir.is_dir():
        assets_dir = static_dir / "assets"
        index_file = static_dir / "index.html"
        if assets_dir.is_dir():
            app.mount("/admin/assets", StaticFiles(directory=assets_dir), name="admin-assets")
            app.mount("/user/assets", StaticFiles(directory=assets_dir), name="user-assets")

        @app.get("/admin/{frontend_path:path}", include_in_schema=False)
        def admin_frontend(frontend_path: str):
            del frontend_path
            return FileResponse(index_file)

        @app.get("/user/{frontend_path:path}", include_in_schema=False)
        def user_frontend(frontend_path: str):
            del frontend_path
            return FileResponse(index_file)

    return app
