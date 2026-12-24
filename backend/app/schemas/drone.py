"""Pydantic schemas for drone registration, updates, and key lifecycle."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.drone import DroneStatus


class DroneCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=100)
    serial_number: str = Field(min_length=1, max_length=64)
    model: str | None = Field(default=None, min_length=1, max_length=100)


class DroneUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=100)
    model: str | None = Field(default=None, max_length=100)
    status: DroneStatus | None = None


class DroneResponse(BaseModel):
    """Public drone representation — never exposes api_key_hash or plaintext key."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    name: str
    serial_number: str
    model: str | None
    status: DroneStatus
    api_key_prefix: str
    api_key_created_at: datetime
    api_key_revoked_at: datetime | None
    last_seen_at: datetime | None
    created_at: datetime
    updated_at: datetime


class DroneCreatedResponse(DroneResponse):
    """Returned once upon drone creation; includes the plaintext API key."""

    api_key: str


class DroneKeyRotatedResponse(BaseModel):
    """Returned once upon API-key rotation; includes the new plaintext API key."""

    drone_id: uuid.UUID
    api_key: str
    api_key_prefix: str
    api_key_created_at: datetime
