from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database import get_db
from app.models import PointAccount, User, utcnow
from app.schemas import LoginRequest, RegisterRequest
from app.security import (
    clear_session_cookie,
    create_session,
    delete_session,
    require_user,
    set_session_cookie,
    verify_password,
    hash_password,
)


router = APIRouter(prefix="/user-api/auth", tags=["user-auth"])


def _public_user(user: User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "role": user.role,
        "status": user.status,
        "lastLoginAt": user.last_login_at,
        "createdAt": user.created_at,
    }


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(
    payload: RegisterRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    if not settings.user_registration_enabled:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="REGISTRATION_DISABLED")
    username = payload.username.strip().lower()
    email = payload.email.strip().lower() if payload.email else None
    duplicate = db.scalar(
        select(User).where(or_(User.username == username, User.email == email if email else False))
    )
    if duplicate is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="USER_ALREADY_EXISTS")
    user = User(username=username, email=email, password_hash=hash_password(payload.password))
    db.add(user)
    try:
        db.flush()
        db.add(PointAccount(user_id=user.id))
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="USER_ALREADY_EXISTS") from exc
    db.refresh(user)
    return {"code": "OK", "message": "注册成功", "data": {"user": _public_user(user)}}


@router.post("/login")
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)) -> dict:
    username = payload.username.strip().lower()
    user = db.scalar(select(User).where(User.username == username, User.role == "user"))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="INVALID_CREDENTIALS")
    if user.status != "active":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="USER_DISABLED")
    user.last_login_at = utcnow()
    token = create_session(db, user)
    db.commit()
    set_session_cookie(response, token)
    return {"code": "OK", "message": "登录成功", "data": {"user": _public_user(user)}}


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    delete_session(db, request.cookies.get(settings.session_cookie_name))
    db.commit()
    clear_session_cookie(response)
    return {"code": "OK", "message": "已退出登录", "data": {}}


@router.get("/session")
def get_session(user: User = Depends(require_user)) -> dict:
    return {"code": "OK", "message": "success", "data": {"user": _public_user(user)}}
