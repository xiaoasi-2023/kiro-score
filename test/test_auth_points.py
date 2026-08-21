from __future__ import annotations

import os

os.environ.setdefault("DATABASE_URL", "sqlite:///./test-auth-points.db")
os.environ.setdefault("COOKIE_SECURE", "true")

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.admin import router as admin_router
from app.api.auth import router as auth_router
from app.api.user import router as user_router
from app.database import Base, get_db
from app.models import PointAccount, PointLedger, RedemptionOrder, SupplierState, User, utcnow
from app.security import hash_password, verify_password


@pytest.fixture()
def database() -> sessionmaker[Session]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, class_=Session)
    with factory.begin() as db:
        admin = User(
            username="admin",
            password_hash=hash_password("admin-password"),
            role="admin",
            status="active",
        )
        db.add(admin)
        db.flush()
        db.add_all((PointAccount(user_id=admin.id), SupplierState(id=1, snapshot_status="available")))
    yield factory
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture()
def client(database: sessionmaker[Session]) -> TestClient:
    app = FastAPI()
    app.include_router(auth_router)
    app.include_router(user_router)
    app.include_router(admin_router)

    def override_db():
        db = database()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    with TestClient(app, base_url="https://testserver") as test_client:
        yield test_client


def _register_and_login(client: TestClient) -> int:
    response = client.post(
        "/user-api/auth/register",
        json={"username": "demo-user", "password": "demo-password"},
    )
    assert response.status_code == 201
    user_id = response.json()["data"]["user"]["id"]
    response = client.post(
        "/user-api/auth/login",
        json={"username": "demo-user", "password": "demo-password"},
    )
    assert response.status_code == 200
    assert client.cookies.get("kiro_session")
    return user_id


def _admin_login(client: TestClient) -> None:
    response = client.post(
        "/admin-api/auth/login",
        json={"username": "admin", "password": "admin-password"},
    )
    assert response.status_code == 200
    assert client.cookies.get("kiro_admin_session")


def test_pbkdf2_password_format_and_verification() -> None:
    encoded = hash_password("correct horse battery staple")
    parts = encoded.split("$")
    assert parts[0] == "pbkdf2_sha256"
    assert parts[1] == "600000"
    assert len(parts) == 4
    assert verify_password("correct horse battery staple", encoded)
    assert not verify_password("wrong password", encoded)


def test_user_registration_login_session_and_overview(client: TestClient) -> None:
    _register_and_login(client)
    session_response = client.get("/user-api/auth/session")
    assert session_response.status_code == 200
    assert session_response.json()["data"]["user"]["username"] == "demo-user"

    overview = client.get("/user-api/overview")
    assert overview.status_code == 200
    assert overview.json()["data"]["points"] == {"available": 0, "frozen": 0}

    duplicate = client.post(
        "/user-api/auth/register",
        json={"username": "demo-user", "password": "another-password"},
    )
    assert duplicate.status_code == 409

    assert client.post("/user-api/auth/logout").status_code == 200
    assert client.get("/user-api/auth/session").status_code == 401


def test_admin_adjusts_points_and_writes_ledger_and_audit(
    client: TestClient,
    database: sessionmaker[Session],
) -> None:
    user_id = _register_and_login(client)
    _admin_login(client)

    add_response = client.post(
        f"/admin-api/users/{user_id}/points",
        headers={"X-Request-ID": "test-add-points"},
        json={"operation": "add", "points": 100, "remark": "测试充值"},
    )
    assert add_response.status_code == 200
    assert add_response.json()["data"]["available"] == 100

    deduct_response = client.post(
        f"/admin-api/users/{user_id}/points",
        json={"operation": "deduct", "points": 30, "remark": "测试扣减"},
    )
    assert deduct_response.status_code == 200
    assert deduct_response.json()["data"]["available"] == 70

    rejected = client.post(
        f"/admin-api/users/{user_id}/points",
        json={"operation": "deduct", "points": 71, "remark": "余额不足"},
    )
    assert rejected.status_code == 409

    with database() as db:
        account = db.get(PointAccount, user_id)
        assert account is not None
        assert account.available_balance == 70
        assert db.scalar(select(func.count(PointLedger.id)).where(PointLedger.user_id == user_id)) == 2


def test_unknown_order_manual_resolution_keeps_queue_paused_until_resume(
    client: TestClient,
    database: sessionmaker[Session],
) -> None:
    user_id = _register_and_login(client)
    _admin_login(client)
    assert client.post(
        f"/admin-api/users/{user_id}/points",
        json={"operation": "add", "points": 20, "remark": "兑换准备"},
    ).status_code == 200

    with database.begin() as db:
        account = db.get(PointAccount, user_id)
        assert account is not None
        account.available_balance = 10
        account.frozen_balance = 10
        order = RedemptionOrder(
            order_no="R-UNKNOWN-1",
            user_id=user_id,
            idempotency_key="unknown-test-key",
            requested_quantity=10,
            delivered_quantity=0,
            frozen_points=10,
            charged_points=0,
            status="UNKNOWN",
            queue_sequence=1,
        )
        db.add(order)
        state = db.get(SupplierState, 1)
        assert state is not None
        state.queue_paused = True
        state.pause_reason = "上游结果待核查"
        state.reserved_quantity = 10

    response = client.post(
        "/admin-api/redemptions/R-UNKNOWN-1/resolve",
        json={
            "outcome": "partial_success",
            "delivered_quantity": 6,
            "upstream_transaction_id": "TX-001",
            "remark": "已核查上游，实际交付 6 个",
            "confirm": "CONFIRM",
        },
    )
    assert response.status_code == 200
    assert response.json()["data"]["status"] == "PARTIAL_SUCCESS"

    queue = client.get("/admin-api/queue").json()["data"]
    assert queue["paused"] is True
    assert client.post("/admin-api/queue/resume", json={"remark": "核查完成"}).status_code == 200

    with database() as db:
        account = db.get(PointAccount, user_id)
        order = db.scalar(select(RedemptionOrder).where(RedemptionOrder.order_no == "R-UNKNOWN-1"))
        state = db.get(SupplierState, 1)
        assert account is not None and order is not None and state is not None
        assert (account.available_balance, account.frozen_balance) == (14, 0)
        assert (order.delivered_quantity, order.charged_points) == (6, 6)
        assert state.reserved_quantity == 0
        assert state.queue_paused is False


def test_create_redemption_is_idempotent_and_cancel_refunds_points(
    client: TestClient,
    database: sessionmaker[Session],
) -> None:
    user_id = _register_and_login(client)
    _admin_login(client)
    assert client.post(
        f"/admin-api/users/{user_id}/points",
        json={"operation": "add", "points": 12, "remark": "兑换测试充值"},
    ).status_code == 200
    with database.begin() as db:
        state = db.get(SupplierState, 1)
        assert state is not None
        state.max_quantity = 100
        state.available_stock = 100
        state.snapshot_status = "available"
        state.snapshot_at = utcnow()

    headers = {"Idempotency-Key": "redeem-test-0001"}
    created = client.post("/user-api/redemptions", headers=headers, json={"quantity": 5})
    assert created.status_code == 202
    assert created.json()["data"]["queuePosition"] == 1
    order_no = created.json()["data"]["orderNo"]

    repeated = client.post("/user-api/redemptions", headers=headers, json={"quantity": 5})
    assert repeated.status_code == 202
    assert repeated.json()["data"]["orderNo"] == order_no
    conflict = client.post("/user-api/redemptions", headers=headers, json={"quantity": 6})
    assert conflict.status_code == 409

    with database() as db:
        account = db.get(PointAccount, user_id)
        assert account is not None
        assert (account.available_balance, account.frozen_balance) == (7, 5)
        assert db.scalar(select(func.count(RedemptionOrder.id))) == 1

    cancelled = client.post(f"/user-api/redemptions/{order_no}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["data"]["status"] == "CANCELLED"
    with database() as db:
        account = db.get(PointAccount, user_id)
        state = db.get(SupplierState, 1)
        assert account is not None and state is not None
        assert (account.available_balance, account.frozen_balance) == (12, 0)
        assert state.reserved_quantity == 0
