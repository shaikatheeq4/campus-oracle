"""Validated query parameters and public paper records."""

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

FilterText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
SearchText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
ExamType = Literal["regular", "supplementary"]


class PaperFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    q: SearchText | None = None
    university: FilterText | None = None
    degree: FilterText | None = None
    branch: FilterText | None = None
    regulation: FilterText | None = None
    academic_year: int | None = Field(None, ge=1, le=4)
    semester: int | None = Field(None, ge=1, le=8)
    exam_year: int | None = Field(None, ge=1900, le=2100)
    exam_type: ExamType | None = None
    sort: Literal["latest", "oldest"] = "latest"
    page: int = Field(1, ge=1, le=10_000)
    page_size: int = Field(20, ge=1, le=100)


class PaperOffering(BaseModel):
    branch: str
    branch_code: str
    academic_year: int | None
    semester: int | None


class PaperSource(BaseModel):
    name: str
    kind: Literal["official", "third_party", "manual"]
    original_url: str | None
    source_page: int | None = None
    publication_date: str | None
    collected_at: str


class Paper(BaseModel):
    id: int
    university: str
    university_code: str
    degree: str
    regulation: str | None
    subject: str
    subject_code: str | None
    exam_year: int | None
    exam_month: int | None
    exam_session: str | None
    exam_type: ExamType | None
    paper_code: str | None
    paper_set: str | None
    maximum_marks: float | None
    duration_minutes: int | None
    verification_status: Literal["verified", "community"]
    offerings: list[PaperOffering]
    sources: list[PaperSource]
    pdf_url: str | None = None
    download_url: str | None = None
    solved: bool | None = None
    analysis_available: bool = False


class PaperPage(BaseModel):
    items: list[Paper]
    total: int
    page: int
    page_size: int


Code = Annotated[str, StringConstraints(
    strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$",
)]
ReviewText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]


class ReviewOffering(BaseModel):
    model_config = ConfigDict(extra="forbid")
    branch: ReviewText
    branch_code: Code
    academic_year: int | None = Field(None, ge=1, le=4)
    semester: int | None = Field(None, ge=1, le=8)

    @model_validator(mode="after")
    def check_term(self):
        if self.academic_year and self.semester and self.academic_year != (self.semester + 1) // 2:
            raise ValueError("Academic year must agree with the semester number.")
        return self


class TopicReview(BaseModel):
    label: FilterText
    unit: FilterText
    syllabus_url: ReviewText
    syllabus_page: int = Field(ge=1, le=10_000)


class PaperReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    university: ReviewText
    university_code: Code
    degree: FilterText
    regulation: Code | None = None
    subject: ReviewText
    subject_code: FilterText | None = None
    offerings: list[ReviewOffering] = Field(default_factory=list, max_length=24)
    exam_year: int | None = Field(None, ge=1900, le=2100)
    exam_month: int | None = Field(None, ge=1, le=12)
    exam_session: FilterText | None = None
    exam_type: ExamType | None = None
    paper_code: FilterText | None = None
    paper_set: FilterText | None = None
    maximum_marks: float | None = Field(None, gt=0, allow_inf_nan=False)
    duration_minutes: int | None = Field(None, gt=0)
    original_url: Annotated[str, StringConstraints(max_length=2048)] | None = None
    publication_date: date | None = None
    link_allowed: bool = False
    view_allowed: bool = False
    download_allowed: bool = False
    analysis_allowed: bool = False
    solved: bool | None = None
    topics: list[TopicReview] = Field(default_factory=list, max_length=30)
    permission_notes: ReviewText


class PaperCorrection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    exam_year: int | None = Field(None, ge=1900, le=2100)
    exam_month: int | None = Field(None, ge=1, le=12)
    exam_session: FilterText | None = None
    exam_type: ExamType | None = None
    paper_code: FilterText | None = None
    paper_set: FilterText | None = None
    maximum_marks: float | None = Field(None, gt=0, allow_inf_nan=False)
    duration_minutes: int | None = Field(None, gt=0)
    solved: bool | None = None


class SubjectMappingReview(BaseModel):
    left_subject_id: int = Field(ge=1, le=2**63 - 1)
    right_subject_id: int = Field(ge=1, le=2**63 - 1)
    relationship: Literal["exact", "partial"]
    confidence: float = Field(ge=0, le=1)
    evidence_notes: ReviewText
    verification_status: Literal["pending", "verified", "rejected"] = "pending"
