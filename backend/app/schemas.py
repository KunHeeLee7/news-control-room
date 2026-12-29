"""Public API fields. Keep internal SQLite and model metadata out of responses."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Error(BaseModel):
    detail: str


class Health(BaseModel):
    status: Literal["ok"] = "ok"
    mode: Literal["demo", "live"]
    filing_search: Literal["not_configured", "ready", "unavailable"] = "not_configured"


class Comparison(BaseModel):
    label: str
    value: str


class Update(BaseModel):
    source: str
    label: str
    url: str


class RelatedArticle(BaseModel):
    publisher: str
    title_ko: str
    url: str


class Event(BaseModel):
    id: str
    status: Literal["신규", "후속"]
    title_ko: str
    summary_ko: str
    key_label: str
    key_value: str
    published_at: str
    importance: int = Field(ge=1, le=5)
    reliability: float = Field(ge=0, le=1)
    buzz: float = Field(ge=0, le=1)
    place: Literal["new", "past", "hidden"]
    major: bool
    compare_title: str
    compare: list[Comparison]
    why_ko: str
    good_ko: str
    worry_ko: str
    updates: list[Update]
    related: list[RelatedArticle]
    example_question: str | None


class VersionedEvent(Event):
    revision: int = Field(ge=1)


class SourceStatus(BaseModel):
    name: str
    ok: bool
    last_success_at: str | None


class EventLists(BaseModel):
    checked_at: str
    fresh: list[Event]
    past: list[Event]
    major: list[Event]
    sources: list[SourceStatus]


class EventChanges(BaseModel):
    checked_at: str
    events: list[Event]


class Company(BaseModel):
    ticker: str
    name_ko: str


class SourceEvidence(BaseModel):
    published_on: str
    section: str
    label: str
    url: str


class EventEvidence(SourceEvidence):
    kind: Literal["event"] = "event"
    article_id: int


class FilingEvidence(SourceEvidence):
    kind: Literal["filing"] = "filing"
    document_id: str
    document_version: int
    part_id: str


class BriefingMatch(BaseModel):
    ticker: str
    relation: Literal["direct", "indirect"]
    reason_ko: str
    unknown_ko: str
    evidence: tuple[EventEvidence, FilingEvidence]


class BriefingCard(BaseModel):
    event_id: str
    revision: int
    title_ko: str
    matches: list[BriefingMatch] = Field(min_length=1)


class Briefings(BaseModel):
    checked_at: str
    analysis_status: Literal["ready", "partial", "unavailable"]
    items: list[BriefingCard]


class _QuestionFields(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, str_strip_whitespace=True)

    question: str = Field(min_length=1, max_length=500)


HISTORY = 6  # Earlier questions and answers sent with a new question.


class Turn(_QuestionFields):
    answer: str = Field(min_length=1)


class AskRequest(_QuestionFields):
    event_id: str | None = Field(default=None, min_length=1)
    ticker: str | None = Field(default=None, min_length=1)
    history: list[Turn] = Field(default_factory=list, max_length=HISTORY)

    @model_validator(mode="after")
    def check_scope(self):
        if self.ticker is not None and not self.ticker.isascii():
            raise ValueError("Expected one ticker")
        return self


class NewsAnswer(BaseModel):
    answer: str
    source: Update | None
    event_ids: list[str] = Field(max_length=8)
    # "general" is the model's own knowledge. It has no source and the screen must say so.
    basis: Literal["sources", "general", "chat", "none"] = "sources"
    # Filing paragraphs of a company the question named.
    extra_evidence: tuple[FilingEvidence, ...] = ()


class FirmAnswer(BaseModel):
    """A question about the company itself, answered from all its verified news and filings."""

    ticker: str
    answer_status: Literal["answered", "insufficient_evidence"]
    answer: str
    # Only what the answer cites. The latest news comes first.
    event_ids: tuple[str, ...] = ()
    basis: Literal["sources", "general", "chat", "none"] = "sources"
    extra_evidence: tuple[FilingEvidence, ...] = ()


class CompanyAnswer(BaseModel):
    event_id: str
    revision: int
    ticker: str
    answer_status: Literal["answered", "insufficient_evidence"]
    answer: str
    evidence: tuple[EventEvidence, FilingEvidence] | tuple[()]
    # Which of the two verified sources the answer cites. The pair itself stays complete.
    used_sources: tuple[Literal["event", "filing"], ...] = ("event", "filing")
    basis: Literal["sources", "general", "chat", "none"] = "sources"
    # Other filing paragraphs found for this question and cited by the answer.
    extra_evidence: tuple[FilingEvidence, ...] = ()
