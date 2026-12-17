"""Pydantic schemas for tenants, projects, and membership management."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class PlatformCreateTenantRequest(BaseModel):
    """Platform-admin tenant creation request with initial owner."""

    slug: str = Field(min_length=2, max_length=64, pattern=r"^[a-z0-9-]+$")
    name: str = Field(min_length=1, max_length=128)
    initial_owner_user_id: UUID


class TenantDetail(BaseModel):
    """Tenant details returned after creation or lookup."""

    id: UUID
    slug: str
    name: str
    status: str
    revision: int
    created_at: datetime


class CreateProjectRequest(BaseModel):
    """Create project request specifying initial project_admin."""

    name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=1000)
    initial_admin_user_id: UUID


class ProjectDetail(BaseModel):
    """Project metadata detail."""

    id: UUID
    tenant_id: UUID
    name: str
    description: str | None
    status: str
    project_role: str | None = None
    revision: int
    created_at: datetime


class TenantMemberItem(BaseModel):
    """Tenant membership item."""

    user_id: UUID
    email: str
    username: str
    role: str
    status: str
    revision: int
    updated_at: datetime


class UpsertTenantMemberRequest(BaseModel):
    """Put tenant membership role and status."""

    role: Literal["tenant_owner", "tenant_admin", "tenant_member"]
    status: Literal["active", "disabled"] = "active"


class ProjectMemberItem(BaseModel):
    """Project membership item."""

    user_id: UUID
    email: str
    username: str
    role: str
    status: str
    revision: int
    updated_at: datetime


class UpsertProjectMemberRequest(BaseModel):
    """Put project membership role and status."""

    role: Literal["project_admin", "analyst", "operator", "auditor"]
    status: Literal["active", "disabled"] = "active"
