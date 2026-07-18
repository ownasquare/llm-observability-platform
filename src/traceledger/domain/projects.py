"""Project, ingest-key, pricing, and budget management contracts."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from traceledger.domain.limits import POSTGRES_BIGINT_MAX

Slug = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        min_length=2,
        max_length=80,
        pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$",
    ),
]


class StrictRequestModel(BaseModel):
    """Reject misspelled or undeclared fields on public mutation payloads."""

    model_config = ConfigDict(extra="forbid")


class ProjectCreate(StrictRequestModel):
    name: str = Field(min_length=2, max_length=120)
    slug: Slug
    description: str | None = Field(default=None, max_length=1000)


class ProjectView(BaseModel):
    id: UUID
    workspace_id: UUID
    name: str
    slug: str
    description: str | None
    created_at: AwareDatetime
    archived_at: AwareDatetime | None

    @classmethod
    def from_record(cls, record: object) -> ProjectView:
        return cls.model_validate(record, from_attributes=True)


class APIKeyCreate(StrictRequestModel):
    name: str = Field(min_length=2, max_length=120)
    scopes: list[str] = Field(default_factory=lambda: ["ingest"], min_length=1, max_length=10)


class APIKeyView(BaseModel):
    id: UUID
    project_id: UUID
    name: str
    prefix: str
    scopes: list[str]
    created_at: AwareDatetime
    last_used_at: AwareDatetime | None
    revoked_at: AwareDatetime | None

    @classmethod
    def from_record(cls, record: object) -> APIKeyView:
        return cls.model_validate(record, from_attributes=True)


class APIKeyCreated(APIKeyView):
    plaintext: str


class BudgetCreate(StrictRequestModel):
    name: str = Field(min_length=2, max_length=120)
    period: str = Field(default="monthly", pattern=r"^(daily|weekly|monthly)$")
    limit_microusd: int = Field(gt=0, le=POSTGRES_BIGINT_MAX)
    warning_percent: int = Field(default=80, gt=0, le=100)
    enabled: bool = True


class BudgetView(BaseModel):
    id: UUID
    project_id: UUID
    name: str
    period: str
    limit_microusd: int
    warning_percent: int
    enabled: bool
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_record(cls, record: object) -> BudgetView:
        return cls.model_validate(record, from_attributes=True)


class BudgetUpdate(StrictRequestModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    limit_microusd: int | None = Field(default=None, gt=0, le=POSTGRES_BIGINT_MAX)
    warning_percent: int | None = Field(default=None, gt=0, le=100)
    enabled: bool | None = None
