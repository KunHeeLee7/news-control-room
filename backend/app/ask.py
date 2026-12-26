"""Request-scoped Q&A over verified SQLite records. The offline answerer is demo-only."""

import hashlib
import json
import re
import secrets
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, PositiveInt

from .briefings import UnsupportedTicker, public_match
from .db import Database, release_label, safe_url, stamp
from .match_store import VisibleMatch, read_verified_match
from .matches import Text, plain_korean
from .schemas import AskRequest, CompanyAnswer, NewsAnswer, Turn, Update

NO_EVIDENCE = "수집한 자료에서 근거를 찾을 수 없어요."
NO_FILING = "이 질문에 답할 사건과 기업 공시 근거를 함께 확인하지 못했어요."
UNAVAILABLE = "지금은 공시를 조회할 수 없어요. 잠시 후 다시 시도해 주세요."
MODEL_ERROR = "지금은 답변을 생성할 수 없어요. 잠시 후 다시 시도해 주세요."
POLICY = "매매 추천과 주가 예측은 제공하지 않아요."
ADVICE = re.compile(
    r"매수|매도|투자추천|종목추천|매매추천|사도될|사야(?:해|하|될|할|돼)|팔아야|살까|팔까|목표가|"
    r"(?:주가|가격).{0,15}(?:예측|예상|전망|오를|내릴|얼마|상승|하락)|buy|sell|pricetarget|predict.*price",
    re.IGNORECASE,
)


class UnknownEvent(Exception):
    pass


class AnswerUnavailable(Exception):
    pass


@dataclass(frozen=True)
class Fact:
    title: str
    text: str


@dataclass(frozen=True)
class AnswerInput:
    question: str
    history: tuple[Turn, ...]
    ticker: str | None
    facts: tuple[Fact, ...]
    reason: str | None = None
    unknown: str | None = None


class Draft(BaseModel):
    """Only text and one-based evidence numbers may come from the answerer."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    # A combined answer may include two independently valid 500-character fields.
    answer: Annotated[Text, AfterValidator(plain_korean), Field(max_length=1600)]
    citations: tuple[PositiveInt, ...]


Answerer = Callable[[AnswerInput], Draft | None]


def demo_answer(data: AnswerInput) -> Draft | None:
    """Small deterministic fixture, not a general factual or investment model."""
    if data.ticker:
        if data.history and re.fullmatch(
            r"(?:그럼|그러면)?\s*(?:더|추가로)?\s*확인할 (?:점|것)은?\??", data.question
        ):
            return Draft(answer=data.unknown, citations=(1, 2))
        if not re.search(r"관련|연결|관계|근거|이유|왜|무슨 상관|어떤 영향|어떻게 영향", data.question):
            return None
        if re.search(r"중단|금지됐|전면 금지|확정|얼마|몇 퍼센트", data.question):
            return None
        return Draft(answer=f"{data.reason} {data.unknown}", citations=(1, 2))
    return Draft(
        answer=" ".join(f"{f.title} {f.text}" for f in data.facts),
        citations=tuple(range(1, len(data.facts) + 1)),
    )


@dataclass(frozen=True)
class _News:
    event_id: str
    revision: int
    fact: Fact
    source: Update


def _terms(question):
    words = re.findall(r"[가-힣A-Za-z0-9]+", question.lower())
    tokens = [re.sub(r"(?<=..)(?:이랑|에서|에는|은|는|을|를|와|과|이|가)$", "", w) for w in words]
    return list(
        dict.fromkeys(
            w
            for w in tokens
            if len(w) >= 2
            and w not in ("소식", "관련", "뉴스", "알려줘", "그럼", "발표", "근거", "어떤", "있어")
        )
    )[:12]


def _news(db, body, history):
    # All search terms are bound parameters. Only the current revision's source can be cited.
    sql = """SELECT e.id,e.revision,e.title_ko,e.summary_ko,a.publisher,a.title,a.url,
                    s.name,u.published_at,u.change_ko
             FROM events e JOIN event_versions v ON v.event_id=e.id AND v.revision=e.revision
             JOIN articles a ON a.id=v.article_id AND a.event_id=e.id AND a.state='done'
             JOIN sources s ON s.id=a.source_id
             LEFT JOIN event_updates u ON u.article_id=a.id
             WHERE e.published_at<=? AND a.published_at<=?"""
    with db.transaction() as c:
        at = stamp()
        if body.event_id:
            rows = c.execute(sql + " AND e.id=?", (at, at, body.event_id)).fetchall()
            if (
                not rows
                and not c.execute(
                    "SELECT 1 FROM events WHERE id=? AND published_at<=?", (body.event_id, at)
                ).fetchone()
            ):
                raise UnknownEvent
        else:
            terms = _terms(body.question)
            if history and (not terms or body.question.startswith(("그럼", "그러면", "그건"))):
                terms += _terms(history[-1].question)
            if not terms:
                return ()
            field = "lower(e.title_ko || ' ' || e.summary_ko || ' ' || e.key_label || ' ' || e.id)"
            where = " OR ".join(f"instr({field}, ?) > 0" for _ in terms)
            rows = c.execute(
                sql + " AND (" + where + ") ORDER BY e.changed_at DESC,e.id LIMIT 3", (at, at, *terms)
            ).fetchall()
        found = []
        for r in rows:
            try:
                url = safe_url(r["url"])
                official = r["change_ko"] is not None
                source = Update(
                    source=r["name"] if official else r["publisher"],
                    label=release_label(r["published_at"], r["change_ko"]) if official else r["title"],
                    url=url,
                )
            except (ValueError, OverflowError):
                continue
            found.append(_News(r["id"], r["revision"], Fact(r["title_ko"], r["summary_ko"]), source))
        return tuple(found)


@dataclass(frozen=True)
class _Company:
    ticker: str
    revision: int
    event: Fact
    checked: VisibleMatch | None


def _company(db, body):
    with db.transaction() as c:
        co = c.execute(
            "SELECT company_id,ticker FROM companies WHERE ticker=?", (body.ticker,)
        ).fetchone()
        if not co:
            raise UnsupportedTicker
        event = c.execute(
            "SELECT title_ko,summary_ko,revision FROM events WHERE id=? AND published_at<=?",
            (body.event_id, stamp()),
        ).fetchone()
        if not event:
            raise UnknownEvent
        row = c.execute(
            "SELECT * FROM event_companies WHERE event_id=? AND revision=? AND company_id=?",
            (body.event_id, event["revision"], co["company_id"]),
        ).fetchone()
        checked = None
        if row and row["state"] == "failed":
            raise AnswerUnavailable(UNAVAILABLE)
        if row and row["state"] == "done" and row["relation"] in ("direct", "indirect"):
            try:
                checked = read_verified_match(db, c, row)
            except OSError as exc:
                raise AnswerUnavailable(UNAVAILABLE) from exc
            except (LookupError, ValueError, OverflowError):
                checked = None
        return _Company(
            co["ticker"], event["revision"], Fact(event["title_ko"], event["summary_ko"]), checked
        )


class QuestionService:
    def __init__(self, answerer: Answerer | None):
        self.answerer = answerer
        # History has no context fields. Keep only bounded, process-local fingerprints,
        # never conversation text. Missing or expired turns cannot enter generation.
        self._secret = secrets.token_bytes(32)
        self._seen = OrderedDict()
        self._lock = Lock()

    def _key(self, scope, question, answer):
        payload = json.dumps([scope, question, answer]).encode()
        return hashlib.blake2b(payload, key=self._secret, digest_size=32).digest()

    def _history(self, scope, body):
        with self._lock:
            return tuple(
                turn
                for turn in body.history
                if self._key(scope, turn.question, turn.answer) in self._seen
            )

    def _remember(self, scope, body, response):
        with self._lock:
            key = self._key(scope, body.question, response.answer)
            self._seen[key] = None
            self._seen.move_to_end(key)
            if len(self._seen) > 1024:
                self._seen.popitem(last=False)
        return response

    def _generate(self, db, data):
        provider = self.answerer
        if provider is None:
            if not db.demo:
                raise AnswerUnavailable(MODEL_ERROR)
            provider = demo_answer
        try:
            draft = provider(data)
            if draft is None:
                return None
            result = Draft.model_validate(draft.model_dump() if isinstance(draft, Draft) else draft)
        except Exception as exc:
            # Only the provider boundary catches arbitrary SDK exceptions. Never expose provider text.
            raise AnswerUnavailable(MODEL_ERROR) from exc
        numbers = result.citations
        if not numbers or len(set(numbers)) != len(numbers) or max(numbers) > len(data.facts):
            return None
        if ADVICE.search(re.sub(r"\s+", "", result.answer)):
            return None
        return result

    def answer(self, db: Database, body: AskRequest):
        label = "[예시] " if db.demo or self.answerer is demo_answer else ""
        restricted = bool(ADVICE.search(re.sub(r"\s+", "", body.question)))
        if body.ticker:
            return self._answer_company(db, body, label, restricted)

        history = self._history(("global",), body) if not body.event_id else ()
        rows = _news(db, body, history)

        def empty(message):
            return NewsAnswer(answer=label + message, source=None, event_ids=[])

        if restricted or not rows:
            return empty(POLICY if restricted else NO_EVIDENCE)
        scope = ("event", body.event_id, rows[0].revision) if body.event_id else ("global",)
        data = AnswerInput(body.question, self._history(scope, body), None, tuple(r.fact for r in rows))
        result = self._generate(db, data)
        if not result or _news(db, body, history) != rows:
            return empty(NO_EVIDENCE)
        cited = [rows[i - 1] for i in result.citations]
        response = NewsAnswer(
            answer=label + result.answer,
            source=cited[0].source if len(cited) == 1 else None,
            event_ids=[] if body.event_id else [r.event_id for r in cited],
        )
        return self._remember(scope, body, response)

    def _answer_company(self, db, body, label, restricted):
        record = _company(db, body)

        def empty(current, message=NO_FILING):
            return CompanyAnswer(
                event_id=body.event_id,
                revision=current.revision,
                ticker=current.ticker,
                answer_status="insufficient_evidence",
                answer=label + message,
                evidence=(),
            )

        if restricted or not record.checked:
            return empty(record, POLICY if restricted else NO_FILING)
        checked = record.checked
        part = checked.paragraphs[0]
        scope = (
            "company",
            body.event_id,
            record.revision,
            record.ticker,
            part.document_id,
            part.document_version,
            part.part_id,
        )
        data = AnswerInput(
            body.question,
            self._history(scope, body),
            record.ticker,
            (record.event, Fact(part.section, part.text)),
            checked.result.reason_ko,
            checked.result.unknown_ko,
        )
        result = self._generate(db, data)
        current = _company(db, body)
        if current != record or not result or set(result.citations) != {1, 2}:
            return empty(current)
        response = CompanyAnswer(
            event_id=body.event_id,
            revision=record.revision,
            ticker=record.ticker,
            answer_status="answered",
            answer=label + result.answer,
            evidence=public_match(checked).evidence,
        )
        return self._remember(scope, body, response)
