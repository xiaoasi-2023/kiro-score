from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ApiResponse(BaseModel):
    code: str = "OK"
    message: str = "success"
    data: Any = None


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=8, max_length=128)
    email: str | None = Field(default=None, max_length=255)

    @field_validator("username")
    @classmethod
    def normalize_username(cls, value: str) -> str:
        return value.strip().lower()


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class RedemptionCreateRequest(BaseModel):
    quantity: int = Field(gt=0)


class UserPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str | None
    role: str
    status: str
    last_login_at: datetime | None
    created_at: datetime


class AdminPointAdjustmentRequest(BaseModel):
    operation: Literal["add", "deduct"]
    points: int = Field(gt=0)
    remark: str = Field(min_length=1, max_length=500)


class UserStatusRequest(BaseModel):
    status: Literal["active", "disabled"]
    remark: str = Field(default="管理员修改用户状态", min_length=1, max_length=500)


class QueuePauseRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class QueueResumeRequest(BaseModel):
    remark: str = Field(min_length=1, max_length=500)


class UnknownResolutionRequest(BaseModel):
    outcome: Literal["success", "partial_success", "failed"]
    delivered_quantity: int = Field(ge=0)
    upstream_transaction_id: str | None = Field(default=None, max_length=128)
    upstream_customer_id: str | None = Field(default=None, max_length=128)
    remark: str = Field(min_length=1, max_length=500)
    confirm: Literal["CONFIRM"]
