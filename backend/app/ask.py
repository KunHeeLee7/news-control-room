"""Request-scoped Q&A over verified SQLite records. The offline answerer is demo-only."""

import re
import unicodedata
from collections.abc import Callable
from dataclasses import astuple, dataclass, field, replace
from datetime import timedelta
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, PositiveInt

from . import indirect, mentions
from .amounts import settled, unsupported
from .briefings import UnsupportedTicker, filing_evidence, public_match
from .chat_memory import ChatMemory
from .db import Database, release_label, safe_url, stamp, time_of
from .match_store import VisibleMatch, load_match_input, read_verified_match
from .matches import Text, plain_korean
from .passages import Card, FirmFound, Found
from .quality import enrich
from .rngd import RngdError
from .schemas import AskRequest, CompanyAnswer, FirmAnswer, NewsAnswer, Turn, Update

HELD_WORDS = 4  # Words kept back while an answer is still being written.
NO_EVIDENCE = "수집한 자료에서 근거를 찾을 수 없어요."
NO_FILING = "이 질문에 답할 사건과 기업 공시 근거를 함께 확인하지 못했어요."
NO_ANSWER = (
    "이 소식과 기업 공시에서 답을 확인하지 못했어요. "
    "누가, 얼마, 언제처럼 알고 싶은 것을 구체적으로 물어보면 찾기 쉬워요."
)
NO_EVENT_ANSWER = (
    "이 소식의 원문에서 답을 확인하지 못했어요. "
    "누가, 얼마, 언제처럼 알고 싶은 것을 구체적으로 물어보면 찾기 쉬워요."
)
NO_NEWS_ANSWER = (
    "모아둔 소식에서 답을 확인하지 못했어요. "
    "지금은 미국 경제 소식과 애플, 엔비디아 같은 미국 기업 10곳을 다루고 있어요."
)
ABILITY = "{} 소식과 공시를 볼 수 있어요. 미국 경제 소식을 찾아 주고, 어려운 경제 용어도 쉽게 설명해요."
ONE_FIRM = (
    "모아둔 소식에서 답을 확인하지 못했어요. 기업을 하나씩 물어보면 그 기업의 공시까지 찾아볼게요."
)
NO_FIRM = "이 기업에 대해 확인된 소식이나 공시를 아직 찾지 못했어요."
NO_FIRM_ANSWER = (
    "모아둔 소식과 공시에서 답을 확인하지 못했어요. "
    "제품, 지역, 금액처럼 알고 싶은 것을 구체적으로 물어보면 찾기 쉬워요."
)
NO_FIRM_NEWS = (
    "이 기업과 관련해 확인된 소식은 아직 없어요. "
    "사업, 제품, 위험처럼 공시에 있을 만한 내용을 물어보면 찾아드릴게요."
)
NO_EXPOSURE = "해당 지역의 소식과 이 기업의 시설이나 공급 계약을 연결할 근거가 부족해요. 실제 피해 여부도 확인되지 않았어요."
NO_IMPACT = "이 자료만으로는 이번 사건이 기업에 미친 실제 영향을 확인할 수 없어요."
UNAVAILABLE = "지금은 공시를 조회할 수 없어요. 잠시 후 다시 시도해 주세요."
MODEL_ERROR = "지금은 답변을 생성할 수 없어요. 잠시 후 다시 시도해 주세요."
ASK_LIMIT = "이 서버의 AI 질문 한도를 다 썼어요. 한도가 초기화된 뒤 다시 시도해 주세요."
BUSY = "AI 서버에 요청이 많아요. 잠시 후 다시 시도해 주세요."
PRIVATE = "서비스 내부 구조나 설정은 알려드릴 수 없어요. 경제 뉴스나 기업에 대해 물어봐 주세요."
PASSAGE = "원문 발췌"
FIRM_NEWS = 8  # News items one answer may use.
FIRM_LATEST = 4  # Always included, so "요즘 어때?" sees the newest ones.
FIRM_SCAN = 200
POLICY = "매매 추천과 주가 예측은 제공하지 않아요."
# Only exempt neutral short-sale terms. Check the rest of the sentence as usual.
SHORT_SALE_TERM = re.compile(
    r"공매도(?=제도|규제|정책|금지|재개|허용|제한|잔고|거래량|비중|현황|동향|개편|관련|란|의미|뜻|"
    r"(?:가|는|의|를)?(?:뭐|무엇|어떤제도|정의|의미|뜻|설명))"
)
ADVICE = re.compile(
    r"매수|매도|투자추천|종목추천|매매추천|사도(?:될|돼|되)|사야(?:해|하|될|할|돼)|"
    r"팔아야|팔아도(?:될|돼|되)|살까|팔까|사세요|파세요|목표가|"
    r"(?:주식|종목)(?:을|를)?(?:사자|팔자)|팔아도좋|투자하는(?:걸|것을)추천|"
    r"(?:주가|가격).{0,15}(?:예측|예상|전망|오를|내릴|얼마|상승|하락)|pricetarget|predict.*price",
    re.IGNORECASE,
)
TRADE_EN = re.compile(
    r"(?<![a-z])(?:b\s*u\s*y|s\s*e\s*l\s*l)(?:ing)?(?![a-z])|"
    r"\b(?:should\s+i\s+short|short\s+(?:this|the)\s+stock|price\s+forecast)\b",
    re.IGNORECASE,
)


# An explanation may say "가격이 상승" or "채권을 매수". Only advice and forecasts are refused there.
GENERAL_ADVICE = re.compile(
    r"투자추천|종목추천|매매추천|목표가|(?:매수|매도|투자)(?:하세요|하시|해보세요|하는(?:게|것이|편이)좋|를?추천)|"
    r"(?:사|파|팔아보|사보)세요|(?:사|파)는(?:게|것이|편이)(?:좋|유리)|"
    r"(?:사야|팔아야)(?:해|하|할|될|돼|되)|(?:사도|팔아도)(?:될|돼|되|괜찮)|팔아도좋|"
    r"(?:매수|매도|투자)(?:하는(?:걸|것을|게|것이|편이|편을))?(?:을|를|가|이)?"
    r"(?:추천(?:해요|합니다|드)|권(?:해요|합니다|해드|장해요)|유리(?:해요|합니다))|"
    # "외국 물건을 살 때 붙는 세금" only explains. "지금이 살 때예요" advises.
    r"(?:지금이|지금은|이제|바로)(?:살|팔)(?:때|타이밍|기회)|"
    r"(?:살|팔)(?:때|타이밍|기회)(?:예요|이에요|입니다|네요|가왔|가됐)|"
    r"(?:주가|주식|종목|코인|비트코인|환율|집값).{0,20}(?:오를|내릴|떨어질|뛸|(?:상승|하락|급등|급락|폭락)할)"
    r"(?:거|것|전망|예상|가능성|수밖)|pricetarget"
)


# Read with its spaces: "회사도 좋은 소식" is not "사도 좋아요".
BUY_OK = re.compile(r"(?:(?<![가-힣])|지금|주식|종목)사도\s*좋")
# A textbook cause and effect, or the meaning of a term, is not a forecast.
EXPLAINS = re.compile(
    r"[가-힣]면(?:집값|환율|주가)(?:이|가|은|는)?(?:오를|내릴|떨어질|상승할|하락할)가능성|"
    r"(?:오를|내릴|떨어질|상승할|하락할)것으로(?:예상|기대)할때|"
    r"(?:때|경우)는[가-힣]{0,15}?(?:살|팔)때(?:예요|이에요|입니다)"
)


def _advises(text: str) -> bool:
    text = unicodedata.normalize("NFKC", text).casefold()
    compact = EXPLAINS.sub(" ", re.sub(r"[\W_]+", "", text))
    return bool(TRADE_EN.search(text) or BUY_OK.search(text) or GENERAL_ADVICE.search(compact))


def _restricted(text: str) -> bool:
    text = unicodedata.normalize("NFKC", text)
    compact = "".join(text.split())
    if compact.rstrip("?.!") == "공매도":
        return False
    if BUY_OK.search(text):
        return True
    return bool(TRADE_EN.search(text) or ADVICE.search(SHORT_SALE_TERM.sub(" ", compact)))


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
    company_names: tuple[str, ...] = ()
    published_on: tuple[str, ...] = ()
    kinds: tuple[str, ...] = ()  # "event" or "filing" for each fact. Only for the company itself.
    links: tuple[tuple[str, str], ...] = ()  # Relation and reason for each event above.
    importance: tuple[int, ...] = ()  # 1 to 5 for each event, when all news is searched.
    period: tuple[str, str, str, bool] | None = None  # Label, first and last day, any news in it.
    covered: tuple[str, ...] = ()  # Every company this service follows.
    aside: bool = False  # The last turn was not about these facts, so "그게 오르면?" is not either.
    # Set only while streaming. An answerer that ignores it still returns the whole answer.
    on_text: Callable[[str], None] | None = field(default=None, repr=False, compare=False)


class Draft(BaseModel):
    """Only text and one-based evidence numbers may come from the answerer."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    # A combined answer may include two independently valid 500-character fields.
    answer: Annotated[Text, AfterValidator(plain_korean), Field(max_length=1600)]
    citations: tuple[PositiveInt, ...]


Answerer = Callable[[AnswerInput], Draft | None]


class General(BaseModel):
    """An answer without sources. "search" means it needs current facts, so it is held back.

    "chat" is a greeting or a question about this conversation, answered from its own turns.
    """

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    kind: Literal["general", "chat", "search", "private"]
    answer: Annotated[Text, AfterValidator(plain_korean), Field(max_length=1600)] | None


def _compact(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def _demo_relation(data: AnswerInput, question: str) -> bool:
    """Accept a complete relation question, never just a keyword within a new claim."""
    names = {_compact(name) for name in (data.ticker, *data.company_names) if name}
    aliases = "|".join(re.escape(name) for name in sorted(names))
    company = rf"(?:(?:이|해당|선택한|관심)?(?:기업|회사|종목)|{aliases})"
    # A named release such as "성장률 발표" must refer to a word in this event's title.
    release = re.fullmatch(r"([가-힣a-z0-9]{2,})발표[와과](.+)", question)
    if release and release[1] != "해당":
        words = {_compact(word) for word in re.findall(r"\w+", data.facts[0].title)}
        if release[1] not in words:
            return False
        question = release[2]
    return bool(
        re.fullmatch(
            rf"(?:(?:이|해당)(?:발표|사건|뉴스|소식)[이가와과은는]?)?"
            rf"(?:왜)?(?:{company}[와과은는이가]?)?"
            r"(?:(?:어떤|무슨)?(?:관련|관련성|관계|상관)이?있(?:어|나요|어요)|"
            r"연결(?:했어|했나요|됐어|됐나요|돼)|(?:관련|연결)(?:된)?(?:이유|근거)(?:는|가뭐야|를알려줘)?)",
            question,
        )
    )


def demo_answer(data: AnswerInput) -> Draft | None:
    """Small deterministic fixture, not a general factual or investment model."""
    if data.kinds:
        return None  # The fixture knows one relation, not the company as a whole.
    if data.ticker:
        question = _compact(data.question).rstrip("?.!")
        if data.history and re.fullmatch(r"(?:그럼|그러면)?(?:더|추가로)?확인할(?:점|것)은?", question):
            return Draft(answer=data.unknown, citations=(1, 2))
        if not _demo_relation(data, question):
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
    article_id: int
    fact: Fact
    source: Update
    published_on: str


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


def _news(db, body, history, ids=()):
    # All search terms are bound parameters. Only the current revision's source can be cited.
    sql = """SELECT e.id,e.revision,e.title_ko,e.summary_ko,a.id article_id,a.publisher,a.title,a.url,
                    s.name,u.published_at,u.change_ko,a.published_at article_at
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
        elif ids:
            marks = ",".join("?" for _ in ids)
            rows = c.execute(
                sql + f" AND e.id IN ({marks}) ORDER BY e.published_at DESC,e.id", (at, at, *ids)
            ).fetchall()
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
            fact = Fact(r["title_ko"], r["summary_ko"])
            day = time_of(r["article_at"]).date().isoformat()
            found.append(_News(r["id"], r["revision"], r["article_id"], fact, source, day))
        return tuple(found)


@dataclass(frozen=True)
class _Company:
    ticker: str
    revision: int
    event: Fact
    checked: VisibleMatch | None
    names: tuple[str, ...]


def _company(db, body):
    with db.transaction() as c:
        co = c.execute(
            "SELECT company_id,ticker,name_ko,name_en FROM companies WHERE ticker=?", (body.ticker,)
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
        text = event["summary_ko"]
        if row and row["state"] == "failed":
            raise AnswerUnavailable(UNAVAILABLE)
        if row and row["state"] == "done" and row["relation"] in ("direct", "indirect"):
            try:
                checked = read_verified_match(db, c, row)
                # The summary often leaves the company out. Add the official sentence the judge read.
                key = body.event_id, event["revision"], co["company_id"]
                said = (
                    None
                    if checked.review_issue
                    else enrich(db, load_match_input(db, *key)).official_context
                )
                if said:
                    text = f"{text} 원문 발췌: {said}"
            except OSError as exc:
                raise AnswerUnavailable(UNAVAILABLE) from exc
            except (LookupError, ValueError, OverflowError):
                checked = None
        return _Company(
            co["ticker"],
            event["revision"],
            Fact(event["title_ko"], text),
            checked,
            (co["name_ko"], co["name_en"]),
        )


def _firm_cards(db, ticker):
    """The company and its judged news, newest first. Each item is verified again before use."""
    with db.transaction() as c:
        firm = c.execute(
            "SELECT company_id,ticker,name_ko,name_en FROM companies WHERE ticker=?", (ticker,)
        ).fetchone()
        if not firm:
            raise UnsupportedTicker
        rows = c.execute(
            """SELECT e.id,e.title_ko,e.summary_ko,v.article_id
               FROM event_companies m JOIN events e ON e.id=m.event_id AND e.revision=m.revision
               JOIN event_versions v ON v.event_id=e.id AND v.revision=e.revision
               WHERE m.company_id=? AND m.state='done' AND m.relation IN ('direct','indirect')
                 AND e.published_at<=? AND v.article_id IS NOT NULL
               ORDER BY e.published_at DESC,e.id LIMIT ?""",
            (firm["company_id"], stamp(), FIRM_SCAN),
        ).fetchall()
    return firm, tuple(
        Card(r["id"], r["article_id"], f"{r['title_ko']}\n{r['summary_ko']}") for r in rows
    )


def _unjudged(db, company_id, ids):
    """Those of the news items whose link to the company has no finished judgement yet."""
    if not ids:
        return []
    marks = ",".join("?" for _ in ids)
    with db.transaction() as c:
        rows = c.execute(
            f"""SELECT m.event_id FROM event_companies m
                JOIN events e ON e.id=m.event_id AND e.revision=m.revision
                WHERE m.company_id=? AND m.state='done' AND m.event_id IN ({marks})""",
            (company_id, *ids),
        ).fetchall()
    done = {r["event_id"] for r in rows}
    return [i for i in ids if i not in done]


def _all_cards(db):
    """All collected news, newest first, and the importance and release time of each."""
    with db.transaction() as c:
        at = stamp()
        rows = c.execute(
            """SELECT e.id,e.title_ko,e.summary_ko,e.importance,a.id article_id,
                      a.published_at article_at FROM events e
               JOIN event_versions v ON v.event_id=e.id AND v.revision=e.revision
               JOIN articles a ON a.id=v.article_id AND a.event_id=e.id AND a.state='done'
               WHERE e.published_at<=? AND a.published_at<=?
               ORDER BY e.published_at DESC,e.id LIMIT ?""",
            (at, at, FIRM_SCAN),
        ).fetchall()
    cards = tuple(Card(r["id"], r["article_id"], f"{r['title_ko']}\n{r['summary_ko']}") for r in rows)
    return cards, {r["id"]: (r["importance"], r["article_at"]) for r in rows}


def _shelf(db, ids=(), span=None):
    """Importance and release time of these news items, or of all news around the asked days.

    The newest FIRM_SCAN of all news leave out older items a company or a period still has.
    """
    if span:
        days = [span.start - timedelta(days=1), span.end + timedelta(days=2)]
        where, args = "a.published_at>=? AND a.published_at<?", [day.isoformat() for day in days]
    elif ids:
        where, args = f"e.id IN ({','.join('?' for _ in ids)})", list(ids)
    else:
        return {}
    with db.transaction() as c:
        at = stamp()
        rows = c.execute(
            f"""SELECT e.id,e.importance,a.published_at article_at FROM events e
                JOIN event_versions v ON v.event_id=e.id AND v.revision=e.revision
                JOIN articles a ON a.id=v.article_id AND a.event_id=e.id AND a.state='done'
                WHERE e.published_at<=? AND a.published_at<=? AND {where}
                ORDER BY e.published_at DESC,e.id LIMIT ?""",
            (at, at, *args, 2 * FIRM_SCAN),
        ).fetchall()
    return {r["id"]: (r["importance"], r["article_at"]) for r in rows}


def _choose(shelf, order, span, weighty, first=()):
    """The news one answer may read: the asked days or the newest first, then the closest."""
    order = [i for i in order if i in shelf]
    asked = [i for i in shelf if span and span.holds(shelf[i][1])]
    if asked:
        top = sorted(asked, key=lambda i: -shelf[i][0])[: FIRM_LATEST - 1]
        near = [i for i in order if i in asked]
        # A date can also be one inside the news, so the closest others stay readable.
        ids = [*dict.fromkeys((*top, *near, *asked))][: FIRM_NEWS - 2]
        return tuple(dict.fromkeys((*ids, *order)))[:FIRM_NEWS]
    latest = list(first or shelf)
    if weighty and latest:
        since = time_of(shelf[latest[0]][1]) - timedelta(days=30)
        recent = [i for i in latest if time_of(shelf[i][1]) >= since]
        latest = sorted(recent, key=lambda i: -shelf[i][0])
    return tuple(dict.fromkeys((*latest[:FIRM_LATEST], *order)))[:FIRM_NEWS]


def _asked(span, shelf):
    """The asked period for the prompt, and whether any of this news is from it."""
    if not span:
        return None
    held = any(span.holds(at) for _, at in shelf.values())
    return span.label, str(span.start), str(span.end), held


@dataclass(frozen=True)
class _Reply:
    """What one company's sources gave: answered, none, rejected by a check, or blocked."""

    state: str
    text: str
    event_ids: tuple[str, ...] = ()
    evidence: tuple = ()


def _unavailable(exc):
    if exc.code == "quota_exhausted":
        return AnswerUnavailable(ASK_LIMIT)
    return AnswerUnavailable(BUSY if exc.status == 429 else MODEL_ERROR)


class QuestionService:
    def __init__(self, answerer: Answerer | None, retriever=None, general=None):
        self.answerer = answerer
        self.general = general
        self.retriever = retriever
        self._memory = None

    def _remembered(self, db):
        """Turns this server never answered cannot enter generation."""
        path = db.path.with_name(f"{db.path.stem}.chat.sqlite3")
        memory = self._memory
        if memory is None or memory.path != path:
            memory = self._memory = ChatMemory(path)
        return memory

    def _history(self, db, scope, body, on_reset, cards=None):
        """An earlier answer is reused only while the news it cited is unchanged and still linked."""
        if not body.history:
            return ()
        memory = self._remembered(db)
        known = None if cards is None else [astuple(card) for card in cards]
        # A gap can change the meaning of a follow-up. Never stitch unrelated turns together.
        if all(memory.holds([scope, t.question, t.answer], known) for t in body.history):
            return tuple(body.history)
        if on_reset is not None:
            on_reset()
        return ()

    def _remember(self, db, scope, body, response, cards=()):
        """Every answer can be followed up, and so can "not found". A refused question cannot."""
        if getattr(response, "answer_status", "") == "insufficient_evidence" and (
            response.basis != "none"
        ):
            return response
        cited = set(getattr(response, "event_ids", ()))
        self._remembered(db).add(
            [scope, body.question, response.answer],
            [astuple(card) for card in cards if card.event_id in cited],
            aside=response.basis in ("general", "none"),
        )
        return response

    def _allowed(self, text, data, refuse):
        """No advice, no wrong amount and nothing the company rules refuse."""
        if _restricted(text) or refuse(text):
            return False
        # A wrong magnitude is the likeliest translation error, for example $50M as 5억 달러.
        sources = [part for fact in data.facts for part in (fact.title, fact.text)]
        return not (self.retriever and unsupported(text, sources, data.question))

    def _preview(self, data, refuse, on_text):
        """Pass on the unfinished answer, but keep the last words back.

        An amount or advice is then complete, and refused, before its first word is shown.
        """
        shown = seen = ""

        def show(text):
            nonlocal shown, seen
            words = [m.end() for m in re.finditer(r"\S+(?=\s)", text)]
            if len(words) <= HELD_WORDS or text[: words[-1]] == seen:
                return
            seen = text[: words[-1]]
            # A long range names its currency last, so its first number waits for that word.
            ready = min(text[: words[-1 - HELD_WORDS]], settled(seen), key=len)
            if not ready or ready == shown:
                return
            try:
                plain_korean(seen)
            except ValueError:
                return
            if self._allowed(seen, data, refuse):
                shown = ready
                on_text(ready)

        return show

    def _generate(self, db, scope, data, on_text=None, refuse=lambda text: False):
        """None: the sources hold no answer. False: an answer was written but failed a check."""
        if data.history:
            last = data.history[-1]
            aside = self._remembered(db).aside([scope, last.question, last.answer])
            data = replace(data, aside=aside)
        provider = self.answerer
        if provider is None:
            if not db.demo:
                raise AnswerUnavailable(MODEL_ERROR)
            provider = demo_answer
        if on_text is not None:
            data = replace(data, on_text=self._preview(data, refuse, on_text))
        try:
            draft = provider(data)
            if draft is None:
                return None
            result = Draft.model_validate(draft.model_dump() if isinstance(draft, Draft) else draft)
        except RngdError as exc:
            raise _unavailable(exc) from exc
        except Exception as exc:
            # Only the provider boundary catches arbitrary SDK exceptions. Never expose provider text.
            raise AnswerUnavailable(MODEL_ERROR) from exc
        numbers = result.citations
        if not numbers:
            return None  # It used no source. Drop the text and ask again as general knowledge.
        if len(set(numbers)) != len(numbers) or max(numbers) > len(data.facts):
            return False
        if data.kinds:
            # These facts come from different events, so a figure must be in one the answer cites.
            data = replace(data, facts=tuple(data.facts[i - 1] for i in numbers))
        return result if self._allowed(result.answer, data, lambda text: False) else False

    def _talk(self, body, history, message, names=(), on_text=None, covered=()):
        """The sources had no answer. Let the model answer general knowledge, or hold it back.

        Returns the text and its basis. "none" means the question needs sources we do not have.
        """
        if self.general is None:
            return message, "sources"  # Nothing here can follow up on a topic without sources.
        held = message, "none"
        data = AnswerInput(body.question, history, body.ticker, (), company_names=names, covered=covered)

        said = tuple(part for turn in history for part in (turn.question, turn.answer))

        def allowed(text, chat=False):
            if _advises(text):
                return False
            if chat:  # It repeats this conversation, so its figures must already be there.
                before = [turn.answer for turn in history]
                if (body.ticker or body.event_id) and indirect.adds_impact(text, before):
                    return False
                return not unsupported(text, said, body.question)
            # Next to a company or a news item, a figure or a loss reads as a fact about it.
            return not (body.ticker or body.event_id) or not (
                indirect.asserts_impact(text) or unsupported(text, (), body.question)
            )

        if on_text is not None:
            seen = ""

            def show(text):
                nonlocal seen
                words = [m.end() for m in re.finditer(r"\S+(?=\s)", text)]
                if len(words) <= HELD_WORDS or not allowed(text):
                    return
                try:
                    plain_korean(text)
                except ValueError:
                    return
                ready = text[: words[-1 - HELD_WORDS]]
                if ready != seen:
                    seen = ready
                    on_text(ready)

            data = replace(data, on_text=show)
        try:
            result = self.general(data)
        except (RngdError, TypeError, ValueError):
            return held  # The sources were searched, so the usual "no source" message is still true.
        if result.kind == "private":
            return PRIVATE, "sources"
        if result.kind == "search" or not result.answer:
            return held
        if not allowed(result.answer, result.kind == "chat"):
            return held
        return result.answer, result.kind

    def _find(self, db, body, history, **scope):
        """Search again for every question. A short follow-up borrows the previous question's words."""
        if self.retriever is None:
            return Found()
        query = "\n".join([turn.question for turn in history[-1:]] + [body.question])
        try:
            return self.retriever(db, query, **scope)
        except RngdError as exc:
            raise _unavailable(exc) from exc

    def answer(
        self,
        db: Database,
        body: AskRequest,
        *,
        on_reset: Callable[[], None] | None = None,
        on_text: Callable[[str], None] | None = None,
    ):
        """on_text receives the answer so far. Only the returned answer is final."""
        label = "[예시] " if db.demo or self.answerer is demo_answer else ""
        restricted = _restricted(body.question)
        if body.ticker and not body.event_id:
            return self._answer_firm(db, body, label, restricted, on_reset, on_text)
        if body.ticker:
            return self._answer_company(db, body, label, restricted, on_reset, on_text)

        if not body.event_id and self.retriever is not None and not restricted:
            return self._answer_all(db, body, label, on_reset, on_text)
        history = self._history(db, ("global",), body, on_reset) if not body.event_id else ()
        rows = _news(db, body, history)

        def empty(message):
            return NewsAnswer(answer=label + message, source=None, event_ids=[])

        if restricted or not rows:
            return empty(POLICY if restricted else NO_EVIDENCE)
        scope = ("event", body.event_id, rows[0].revision) if body.event_id else ("global",)
        if body.event_id:
            history = self._history(db, scope, body, on_reset)
        facts = [r.fact for r in rows]
        days = [r.published_on for r in rows]
        if body.event_id:
            found = self._find(db, body, history, article_id=rows[0].article_id)
            facts += [Fact(PASSAGE, text) for text in found.news]
            days += days[:1] * len(found.news)
        data = AnswerInput(body.question, history, None, tuple(facts), published_on=tuple(days))
        result = self._generate(db, scope, data, on_text)
        if _news(db, body, history) != rows:
            return empty(NO_EVIDENCE)
        if not result:
            return self._general_news(
                db, scope, body, history, label, NO_EVENT_ANSWER, on_text, result is False
            )
        # Every passage comes from the one article behind the card.
        cited = rows if body.event_id else [rows[i - 1] for i in result.citations]
        response = NewsAnswer(
            answer=label + result.answer,
            source=cited[0].source if len(cited) == 1 else None,
            event_ids=[] if body.event_id else [r.event_id for r in cited],
        )
        return self._remember(db, scope, body, response)

    def _general_news(
        self, db, scope, body, history, label, message, on_text, rejected=False, names=(), covered=()
    ):
        """A rejected answer must not come back as general knowledge."""
        text, basis = (
            (message, "none")
            if rejected
            else self._talk(body, history, message, names, on_text, covered)
        )
        response = NewsAnswer(answer=label + text, source=None, event_ids=[], basis=basis)
        return response if text == PRIVATE else self._remember(db, scope, body, response)

    def _answer_all(self, db, body, label, on_reset, on_text):
        """Search every collected news item by meaning, and the filings of a company it names."""
        scope = ("global",)
        cards, shelf = _all_cards(db)
        history = self._history(db, scope, body, on_reset, cards)
        with db.transaction() as c:
            covered = c.execute(
                "SELECT ticker,name_ko,name_en FROM companies ORDER BY ticker"
            ).fetchall()
        if mentions.ABILITY.search(body.question):
            names = ", ".join(row["name_ko"] for row in covered)
            response = NewsAnswer(
                answer=label + ABILITY.format(names), source=None, event_ids=[], basis="chat"
            )
            return self._remember(db, scope, body, response, cards)
        named = mentions.companies(body.question, covered)
        firm = named[0] if len(named) == 1 else None
        earlier = None if named else self._earlier_firm(db, scope, history, covered)
        asks_firm = mentions.THAT_FIRM.search(body.question) or mentions.FIRM_TOPIC.search(body.question)
        if earlier and asks_firm:
            firm, earlier = earlier, None

        def titled(rows):
            """News with one of these companies in its title."""
            return [c.event_id for c in cards if mentions.companies(c.text.split("\n")[0], rows)]

        def from_firm(row, sure=True):
            """The finished response, or None when the company's sources hold no answer.

            Without sure the company is only a guess, so a refused answer is dropped as well.
            """
            about = body.model_copy(update={"ticker": row["ticker"]})
            try:
                reply = self._ask_firm(
                    db,
                    about,
                    scope,
                    history,
                    on_text,
                    own=titled([row]),
                    focus=(span, weighty),
                )
            except AnswerUnavailable as exc:
                if str(exc) != UNAVAILABLE:
                    raise
                return None  # Its filings cannot be read now. The news still can.
            if reply.state == "none" or (reply.state != "answered" and not sure):
                return None
            response = NewsAnswer(
                answer=label + reply.text,
                source=None,
                event_ids=list(reply.event_ids),
                basis="sources" if reply.state == "answered" else "none",
                extra_evidence=reply.evidence,
            )
            return self._remember(db, scope, body, response, cards)

        span = mentions.period(body.question)
        if not span and history and mentions.ORDINAL.search(body.question):
            span = mentions.period(history[-1].question)
        if span:  # Older than the newest news, but still collected.
            shelf = shelf | _shelf(db, span=span)
        weighty = bool(mentions.WEIGHTY.search(body.question))
        if firm and (response := from_firm(firm)):
            return response
        result = rows = None
        if cards:
            query = "\n".join([turn.question for turn in history[-1:]] + [body.question])
            try:
                found = self.retriever.firm(db, query, cards, at=stamp())
            except RngdError as exc:
                raise _unavailable(exc) from exc
            first = titled(covered) if mentions.FIRM_NEWS.search(body.question) else ()
            ids = _choose(shelf, found.order, span, weighty, first)
            rows = _news(db, body, history, ids)
        if rows:
            facts = []
            for r in rows:
                passages = found.news.get(r.event_id)
                text = "\n".join([r.fact.text, f"[{PASSAGE}]", *passages]) if passages else r.fact.text
                facts.append(Fact(r.fact.title, text))
            data = AnswerInput(
                body.question,
                history,
                None,
                tuple(facts),
                published_on=tuple(r.published_on for r in rows),
                kinds=("event",) * len(rows),
                importance=tuple(shelf[r.event_id][0] for r in rows),
                period=_asked(span, shelf),
            )
            result = self._generate(db, scope, data, on_text)
            if _news(db, body, history, ids) != rows:
                return NewsAnswer(answer=label + NO_NEWS_ANSWER, source=None, event_ids=[])
        if not result:
            guess = result is None and earlier and mentions.leans_on_context(body.question)
            if guess and (response := from_firm(earlier, sure=False)):
                return response
            message = NO_FIRM_ANSWER if firm else ONE_FIRM if len(named) > 1 else NO_NEWS_ANSWER
            about, names = body, ()
            if firm:  # Next to a company, general knowledge follows the stricter company rules.
                about = body.model_copy(update={"ticker": firm["ticker"]})
                names = (firm["name_ko"], firm["name_en"])
            return self._general_news(
                db,
                scope,
                about,
                history,
                label,
                message if cards else NO_EVIDENCE,
                on_text,
                result is False,
                names,
                tuple(row["name_ko"] for row in covered),
            )
        cited = [rows[i - 1] for i in sorted(result.citations)]
        response = NewsAnswer(
            answer=label + result.answer,
            source=cited[0].source if len(cited) == 1 else None,
            event_ids=[r.event_id for r in cited],
        )
        return self._remember(db, scope, body, response, cards)

    def _earlier_firm(self, db, scope, history, covered):
        """The one company this conversation is still about. "경쟁사는?" does not repeat its name."""
        for turn in reversed(history):
            if named := mentions.companies(turn.question, covered):
                return named[0] if len(named) == 1 else None
            about_firm = mentions.FIRM_TOPIC.search(turn.question) or mentions.THAT_FIRM.search(
                turn.question
            )
            if not about_firm:
                return None  # The conversation moved to something else.
        return None

    def _answer_firm(self, db, body, label, restricted, on_reset, on_text):
        """Answer from everything verified about one company, not from one chosen news item."""
        firm, cards = _firm_cards(db, body.ticker)

        def empty(message):
            return FirmAnswer(
                ticker=firm["ticker"], answer_status="insufficient_evidence", answer=label + message
            )

        if restricted:
            return empty(POLICY)
        scope = ("firm", firm["ticker"])
        history = self._history(db, scope, body, on_reset, cards)
        reply = self._ask_firm(db, body, scope, history, on_text, (firm, cards))
        if reply.state == "blocked":
            return empty(reply.text)
        if reply.state == "answered":
            response = FirmAnswer(
                ticker=firm["ticker"],
                answer_status="answered",
                answer=label + reply.text,
                event_ids=reply.event_ids,
                extra_evidence=reply.evidence,
            )
            return self._remember(db, scope, body, response, cards)
        names = (firm["name_ko"], firm["name_en"])
        text, basis = (
            (reply.text, "none")
            if reply.state == "rejected"
            else self._talk(body, history, reply.text, names, on_text)
        )
        response = FirmAnswer(
            ticker=firm["ticker"],
            answer_status="answered" if basis in ("general", "chat") else "insufficient_evidence",
            answer=label + text,
            basis=basis,
        )
        return self._remember(db, scope, body, response, cards)

    def _ask_firm(self, db, body, scope, history, on_text, known=None, own=(), focus=(None, False)):
        """Search one company's verified news and filings, and answer from them if they can.

        own is news with the company in its title. It is read even while its judgement waits.
        focus (the asked period, and whether important news was asked) chooses what is read.
        """
        firm, cards = known or _firm_cards(db, body.ticker)
        found = FirmFound(tuple(card.event_id for card in cards))
        if self.retriever is not None:
            query = "\n".join([turn.question for turn in history[-1:]] + [body.question])
            try:
                found = self.retriever.firm(db, query, cards, company_id=firm["company_id"], at=stamp())
            except RngdError as exc:
                raise _unavailable(exc) from exc

        def read(event_id):
            try:
                return _company(db, body.model_copy(update={"event_id": event_id}))
            except UnknownEvent:
                return None

        own = _unjudged(db, firm["company_id"], own)
        first, order = [card.event_id for card in cards][:FIRM_LATEST], found.order
        span, weighty = focus
        shelf = {}
        if span or weighty:
            shelf = _shelf(db, dict.fromkeys((*own, *(card.event_id for card in cards))))
            picked = _choose(shelf, order, span, weighty)
            # Unjudged news is read below. A failed judgement must not end the whole search here.
            order, first = [i for i in picked if i not in own], ()
            own = [i for i in picked if i in own]
        own = own[:FIRM_LATEST]
        # The company is not a scope of this lookup, only the ids are.
        waiting = _news(db, body, history, own) if own else ()
        latest = [card.event_id for card in cards]
        chosen = {}
        for event_id in dict.fromkeys((*first, *order)):
            record = read(event_id)
            if record and record.checked and not record.checked.review_issue:
                chosen[event_id] = record
            if len(chosen) >= FIRM_NEWS - len(waiting):
                break
        news = [(i, chosen[i]) for i in latest if i in chosen]
        # Without a search, the paragraphs that linked each news item still describe the company.
        filings = tuple(dict.fromkeys(found.filings or [r.checked.primary for _, r in news]))[:FIRM_NEWS]
        names = (firm["name_ko"], firm["name_en"])

        if not news and not filings and not waiting:
            return _Reply("none", NO_FIRM)
        items = []  # Release day, id, fact, and how it is linked to the company.
        for event_id, record in news:
            text = record.event.text
            if passages := found.news.get(event_id):
                text = "\n".join([text, f"[{PASSAGE}]", *passages])
            day = public_match(record.checked).evidence[0].published_on
            link = (record.checked.result.relation, record.checked.result.reason_ko)
            items.append((day, event_id, Fact(record.event.title, text), link))
        for r in waiting:
            items.append((r.published_on, r.event_id, r.fact, ("direct", "제목에 이 회사가 나온 소식")))
        items.sort(key=lambda item: item[0], reverse=True)
        sources = tuple(filing_evidence(firm["ticker"], part) for part in filings)
        data = AnswerInput(
            body.question,
            history,
            firm["ticker"],
            (*(fact for _, _, fact, _ in items), *(Fact(part.section, part.text) for part in filings)),
            company_names=names,
            published_on=(*(day for day, *_ in items), *(s.published_on for s in sources)),
            kinds=("event",) * len(items) + ("filing",) * len(filings),
            links=tuple(link for *_, link in items),
            importance=tuple(shelf[i][0] for _, i, *_ in items) if weighty else (),
            period=_asked(span, shelf),
        )
        # Citations arrive last, so an unfinished answer follows the strictest rule.
        indirect_news = {i for i, (*_, link) in enumerate(items, 1) if link[0] == "indirect"}
        refuse = indirect.asserts_impact if indirect_news else lambda text: False
        result = self._generate(db, scope, data, on_text, refuse)
        if any(read(event_id) != record for event_id, record in news) or (
            own and _news(db, body, history, own) != waiting
        ):
            return _Reply(
                "blocked", NO_FIRM_ANSWER
            )  # The news changed while the answer was being written.
        if not result:
            message = NO_FIRM_ANSWER if items else NO_FIRM_NEWS
            return _Reply("rejected" if result is False else "none", message)
        if indirect_news.intersection(result.citations) and refuse(result.answer):
            return _Reply("blocked", NO_IMPACT)
        cited = sorted(result.citations)
        return _Reply(
            "answered",
            result.answer,
            tuple(items[i - 1][1] for i in cited if i <= len(items)),
            tuple(sources[i - len(items) - 1] for i in cited if i > len(items)),
        )

    def _answer_company(self, db, body, label, restricted, on_reset, on_text):
        record = _company(db, body)

        def empty(current, message=NO_FILING):
            return CompanyAnswer(
                event_id=body.event_id,
                revision=current.revision,
                ticker=current.ticker,
                answer_status="insufficient_evidence",
                answer=label + message,
                evidence=(),
                used_sources=(),
            )

        if restricted or not record.checked:
            return empty(record, POLICY if restricted else NO_FILING)
        checked = record.checked
        if checked.review_issue:
            return empty(
                record, NO_EXPOSURE if checked.review_issue == "missing_local_exposure" else NO_FILING
            )
        part = checked.primary
        scope = (
            "company",
            body.event_id,
            record.revision,
            record.ticker,
            part.document_id,
            part.document_version,
            part.part_id,
        )
        history = self._history(db, scope, body, on_reset)
        found = self._find(
            db,
            body,
            history,
            article_id=checked.article.article_id,
            company_id=part.company_id,
            event_at=checked.article.published_at,
        )
        more = tuple(p for p in found.filings if p != part)
        shown = public_match(checked).evidence
        extra = tuple(filing_evidence(record.ticker, p) for p in more)
        event = record.event
        if found.news:
            event = Fact(event.title, "\n".join([event.text, f"[{PASSAGE}]", *found.news]))
        data = AnswerInput(
            body.question,
            history,
            record.ticker,
            (event, *(Fact(p.section, p.text) for p in (part, *more))),
            checked.result.reason_ko,
            checked.result.unknown_ko,
            company_names=record.names,
            published_on=tuple(item.published_on for item in (*shown, *extra)),
        )
        refuse = indirect.asserts_impact if checked.result.relation == "indirect" else lambda text: False
        result = self._generate(db, scope, data, on_text, refuse)
        current = _company(db, body)
        if current != record:
            return empty(current)
        if not result:
            text, basis = (
                (NO_ANSWER, "none")
                if result is False
                else self._talk(body, history, NO_ANSWER, record.names, on_text)
            )
            response = CompanyAnswer(
                event_id=body.event_id,
                revision=record.revision,
                ticker=record.ticker,
                answer_status="answered" if basis in ("general", "chat") else "insufficient_evidence",
                answer=label + text,
                evidence=(),
                used_sources=(),
                basis=basis,
            )
            return self._remember(db, scope, body, response)
        if refuse(result.answer):
            return empty(current, NO_IMPACT)
        response = CompanyAnswer(
            event_id=body.event_id,
            revision=record.revision,
            ticker=record.ticker,
            answer_status="answered",
            answer=label + result.answer,
            evidence=shown,
            used_sources=tuple(s.kind for i, s in enumerate(shown, 1) if i in result.citations),
            extra_evidence=tuple(extra[i - 3] for i in sorted(result.citations) if i > 2),
        )
        return self._remember(db, scope, body, response)
