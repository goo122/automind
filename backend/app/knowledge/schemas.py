"""Pydantic request and response schemas for knowledge bases, documents, jobs, and chunks."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class CreateKnowledgeBaseRequest(BaseModel):
    """Create a project-scoped knowledge base."""

    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)


class KnowledgeBaseDetail(BaseModel):
    """Knowledge base metadata and active index generation pointer."""

    id: UUID
    tenant_id: UUID
    project_id: UUID
    name: str
    description: str
    status: str
    active_generation_id: UUID | None
    revision: int
    created_at: datetime
    updated_at: datetime


class DocumentVersionSummary(BaseModel):
    """Immutable uploaded/published/superseded document version snapshot."""

    id: UUID
    version_no: int
    filename: str
    mime_type: str
    size_bytes: int
    checksum_sha256: str
    display_name: str
    category: str
    tags: list[str]
    effective_from: datetime | None
    effective_to: datetime | None
    status: str
    scan_status: str
    published_at: datetime | None
    superseded_at: datetime | None
    history_expires_at: datetime | None
    created_at: datetime


class JobSummary(BaseModel):
    """Asynchronous document ingestion or rebuild job status."""

    id: UUID
    tenant_id: UUID
    project_id: UUID
    kb_id: UUID
    document_id: UUID
    version_id: UUID
    generation_id: UUID
    build_id: UUID
    job_type: str
    status: str
    attempt: int
    max_attempts: int
    lease_epoch: int
    error_code: str | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None


class DocumentDetail(BaseModel):
    """Logical document with published and desired version pointers."""

    id: UUID
    tenant_id: UUID
    project_id: UUID
    kb_id: UUID
    title: str
    status: str
    revision: int
    latest_version_no: int
    published_version_id: UUID | None
    desired_version_id: UUID | None
    published_version: DocumentVersionSummary | None = None
    desired_version: DocumentVersionSummary | None = None
    latest_job: JobSummary | None = None
    withdrawn_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class DocumentUploadResult(BaseModel):
    """Response returned on 202 Accepted document or version upload."""

    document: DocumentDetail
    version: DocumentVersionSummary
    job: JobSummary


class ChunkDetail(BaseModel):
    """Inspectable chunk detail for published or non-expired superseded citations."""

    id: UUID
    document_id: UUID
    version_id: UUID
    generation_id: UUID
    build_id: UUID
    chunk_index: int
    page_start: int | None
    page_end: int | None
    section_path: str
    content: str
    token_count: int
    document_status: str
    version_status: str
    display_name: str
    category: str
    tags: list[str]
    effective_from: datetime | None
    effective_to: datetime | None
    created_at: datetime


class CreateIndexRebuildRequest(BaseModel):
    """Trigger a shadow generation rebuild or verified generation switch-back."""

    action: str = Field(default="rebuild", pattern="^(rebuild|switch_back)$")
    embedding_space_id: UUID | None = None
    target_generation_id: UUID | None = None


class IndexRebuildDetail(BaseModel):
    """Shadow index generation rebuild or switch-back job status."""

    id: UUID
    tenant_id: UUID
    project_id: UUID
    kb_id: UUID
    source_generation_id: UUID
    target_generation_id: UUID
    action: str
    status: str
    total_docs: int
    built_docs: int
    error_code: str | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None
