"""Request/response models. These define the OpenAPI contract for the frontend."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

SourceType = Literal["pdf", "ctgov", "pubmed"]
DocStatus = Literal["queued", "processing", "ready", "failed"]
JobStatus = Literal["queued", "parsing", "embedding", "ready", "failed"]
ChunkType = Literal["text", "table", "figure", "registry"]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- auth -------------------------------------------------------------------------
class Credentials(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=72)


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"


class UserOut(ORM):
    id: uuid.UUID
    email: EmailStr
    created_at: datetime


class StorageUsage(BaseModel):
    used_bytes: int
    quota_bytes: int
    max_file_bytes: int


class MeResponse(UserOut):
    storage: StorageUsage


# --- projects ---------------------------------------------------------------------
class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)


class ProjectOut(ORM):
    id: uuid.UUID
    name: str
    description: str
    created_at: datetime
    updated_at: datetime
    document_count: int = 0


# --- documents --------------------------------------------------------------------
class DocumentOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    source_type: SourceType
    status: DocStatus
    error: str | None
    title: str | None
    authors: list[str]
    year: int | None
    journal: str | None
    doi: str | None
    pmid: str | None
    pmcid: str | None
    nct_ids: list[str]
    page_count: int
    paginated: bool = Field(description="False when 'pages' are virtual sections (registry records, XML full text, abstracts)")
    abstract_only: bool
    byte_size: int
    file_name: str | None
    source_url: str | None
    extra: dict
    created_at: datetime


class JobOut(ORM):
    id: uuid.UUID
    document_id: uuid.UUID
    kind: SourceType
    status: JobStatus
    progress: int
    message: str | None
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class ImportResponse(BaseModel):
    document: DocumentOut
    job: JobOut | None = Field(description="null when the document already existed in the project (duplicate)")
    duplicate: bool


class CtgovImport(BaseModel):
    nct_id: str = Field(pattern=r"^\s*[Nn][Cc][Tt]\d{8}\s*$", examples=["NCT04280705"])


class PubmedImport(BaseModel):
    pmid: str | None = Field(default=None, pattern=r"^\d{1,9}$")
    pmcid: str | None = Field(default=None, pattern=r"^(?i:PMC)\d{1,9}$")


class PubmedSearchIn(BaseModel):
    query: str = Field(min_length=2, max_length=300)
    open_access_only: bool = False
    page_size: int = Field(default=10, ge=1, le=25)


class PubmedResult(BaseModel):
    pmid: str | None
    pmcid: str | None
    title: str
    authors: list[str]
    year: int | None
    journal: str | None
    doi: str | None
    abstract: str
    is_open_access: bool
    license: str | None
    has_pdf_link: bool


class DocumentPage(BaseModel):
    page_number: int
    text: str
    label: str | None


# --- search -----------------------------------------------------------------------
class SearchRequest(BaseModel):
    project_id: uuid.UUID
    query: str = Field(min_length=2, max_length=1000)
    top_k: int = Field(default=10, ge=1, le=50)
    mode: Literal["hybrid", "dense", "lexical"] = "hybrid"
    rerank: bool | None = Field(default=None, description="null = server default")
    document_ids: list[uuid.UUID] | None = None
    sections: list[str] | None = None
    chunk_types: list[ChunkType] | None = None


class Citation(BaseModel):
    document_id: uuid.UUID
    document_title: str | None
    source_type: SourceType
    page_start: int | None
    page_end: int | None
    paginated: bool
    section: str | None
    chunk_type: ChunkType
    label: str = Field(description="Human-readable citation, e.g. 'Smith 2020 - Results - p.4'")


class HitOut(BaseModel):
    chunk_id: int
    score: float
    text: str
    citation: Citation
    ranks: dict[str, int]


class SearchResponse(BaseModel):
    query: str
    mode: str
    reranked: bool
    took_ms: int
    hits: list[HitOut]


class HealthOut(BaseModel):
    status: Literal["ok"]
    database: bool
