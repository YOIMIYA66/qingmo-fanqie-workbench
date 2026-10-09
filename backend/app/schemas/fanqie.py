from typing import Annotated, Literal
from datetime import date

from pydantic import BaseModel, Field, field_validator


class WorkbenchConfig(BaseModel):
    topic: str = Field(default="", max_length=3000)
    # Public, unauthenticated data only. Author cookies never go to this service.
    reader_api_base: str = Field(default="http://101.35.133.34:5000", max_length=500)
    book_id: str = Field(default="", pattern=r"^\d{0,30}$")
    book_name: str = Field(default="", max_length=200)
    chapter_count: int = Field(default=20, ge=1, le=2000)
    target_words: int = Field(default=2500, ge=1000, le=8000)
    interval_seconds: int = Field(default=15, ge=5, le=3600)


class CreateWorkbenchRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class ConfigRequest(WorkbenchConfig):
    revision: int


class MessageRequest(BaseModel):
    revision: int
    message: str = Field(min_length=1, max_length=8000)


class OutlineChapter(BaseModel):
    number: int = Field(ge=1, le=2000)
    title: str = Field(min_length=1, max_length=100)
    synopsis: str = Field(min_length=10, max_length=3000)


class OutlinePlan(BaseModel):
    premise: str = Field(min_length=10, max_length=10000)
    ending: str = Field(min_length=5, max_length=5000)
    chapters: list[OutlineChapter] = Field(min_length=1, max_length=2000)


class OutlineRequest(OutlinePlan):
    revision: int


class RevisionRequest(BaseModel):
    revision: int


class ReleaseRefreshRequest(RevisionRequest):
    chapter_numbers: list[Annotated[int, Field(strict=True, ge=1)]] | None = Field(default=None, min_length=1)

    @field_validator('chapter_numbers')
    @classmethod
    def unique_chapters(cls, value):
        if value is not None and len(value) != len(set(value)):
            raise ValueError('章节编号不能重复')
        return value


class RunRequest(RevisionRequest):
    mode: Literal["generate", "submit"] = "generate"
    authorize_submission: bool = False
    through_chapter: int | None = Field(default=None, ge=1, le=2000)


class SourceRequest(BaseModel):
    revision: int
    title: str = Field(min_length=1, max_length=300)
    url: str = Field(default="", max_length=1500)
    text: str = Field(min_length=1, max_length=30000)


class SelectionRequest(RevisionRequest):
    source_ids: list[str] = Field(max_length=100)


class ReconcileRequest(BaseModel):
    # An unconfirmed attempt can only be retried after an explicit human check.
    confirmed_absent: bool = False
    accepted_remote_id: str = Field(default="", pattern=r"^\d{0,30}$")


class GeneratedChapter(BaseModel):
    content: str = Field(min_length=100, max_length=40000)
    summary: str = Field(min_length=10, max_length=3000)
    continuity: str = Field(min_length=10, max_length=10000)


class AcceptedReleaseReceipt(BaseModel):
    number: int = Field(ge=1, le=2000)
    remote_id: str = Field(pattern=r'^\d{1,30}$')
    content_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    submitted_at: str = Field(max_length=60)


class ReleasePrepareRequest(RevisionRequest):
    first_day: date
    replace_count: int = Field(default=2, ge=0, le=2000)
    draft_id: str = Field(default='', pattern=r'^\d{0,30}$')
    accepted_receipts: list[AcceptedReleaseReceipt] = Field(default_factory=list, max_length=2000)


class ReleaseStartRequest(ReleaseRefreshRequest):
    authorize_submission: bool = False


class ReleaseDraftRecoveryRequest(RevisionRequest):
    number: int = Field(ge=1, le=2000)
    draft_id: str = Field(pattern=r'^\d{1,30}$')


class ReleaseRejectedRecoveryRequest(RevisionRequest):
    number: int = Field(ge=1, le=2000)
    authorize_retry: bool = False


class ReleaseVolume(BaseModel):
    name: str = Field(min_length=1,max_length=30)
    first: int = Field(ge=1,le=2000)
    last: int = Field(ge=1,le=2000)


class ReleaseVolumesRequest(RevisionRequest):
    volumes: list[ReleaseVolume] = Field(min_length=1,max_length=100)


class ReschedulePrepareRequest(RevisionRequest):
    first_day: date


class RescheduleApplyRequest(RevisionRequest):
    authorize_schedule_change: bool = False
