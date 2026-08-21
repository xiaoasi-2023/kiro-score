from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, select
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    pass


def _make_engine():
    settings = get_settings()
    database_url = settings.database_url
    if database_url.startswith("postgresql://"):
        database_url = "postgresql+psycopg://" + database_url.removeprefix("postgresql://")
    connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
    return create_engine(
        database_url,
        pool_pre_ping=True,
        connect_args=connect_args,
    )


engine = _make_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, class_=Session)


def get_db() -> Generator[Session, None, None]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def init_db() -> None:
    """Create the V1 schema and singleton rows used by the application."""
    from app.models import PointAccount, SupplierState, User
    from app.security import hash_password

    Base.metadata.create_all(bind=engine)
    settings = get_settings()
    with SessionLocal.begin() as session:
        if session.get(SupplierState, 1) is None:
            session.add(SupplierState(id=1))

        admin = session.scalar(select(User).where(User.username == settings.admin_username))
        configured_hash = settings.admin_password_hash
        if configured_hash is None and settings.admin_password:
            configured_hash = hash_password(settings.admin_password)
        if admin is None and configured_hash:
            admin = User(
                username=settings.admin_username,
                password_hash=configured_hash,
                role="admin",
                status="active",
            )
            session.add(admin)
            session.flush()
            session.add(PointAccount(user_id=admin.id))
