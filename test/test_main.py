from __future__ import annotations

from dataclasses import replace

from fastapi.testclient import TestClient

from app import main as main_module
from app.config import get_settings


class FakeSupplier:
    instances: list["FakeSupplier"] = []

    def __init__(self, **_kwargs: object) -> None:
        self.preview_calls = 0
        self.instances.append(self)

    async def preview(self) -> None:
        self.preview_calls += 1

    async def aclose(self) -> None:
        return None


def test_stock_auto_refresh_is_disabled_by_default(monkeypatch) -> None:
    FakeSupplier.instances.clear()
    monkeypatch.setattr(main_module, "KiroSupplierClient", FakeSupplier)
    monkeypatch.setattr(main_module, "init_db", lambda: None)
    settings = replace(
        get_settings(),
        upstream_customer_email="supplier@example.com",
        upstream_customer_password="supplier-password",
        upstream_stock_auto_refresh_enabled=False,
        queue_worker_enabled=False,
        admin_static_dir="missing-static-directory",
    )

    with TestClient(main_module.create_app(settings)):
        pass

    assert len(FakeSupplier.instances) == 1
    assert FakeSupplier.instances[0].preview_calls == 0
