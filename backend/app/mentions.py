"""What a question to the whole news chat names: a covered company, a period, or "important"."""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import pairwise

from .db import KST, time_of

# Names people type that the companies table does not hold.
ALIASES = {
    "GOOGL": ("구글", "google", "유튜브", "youtube"),
    "META": ("페이스북", "facebook", "인스타그램", "instagram"),
    "MSFT": ("마소",),
    "NVDA": ("엔비디어",),
}
# 애플리케이션 and 메타버스 only start like a company, and 아마존 is also a river. 알파벳 순이익 and
# 아마존 강세 are about the companies.
OTHER_WORDS = re.compile(
    r"애플(?:리케이션|파이|민트|망고)|메타(?:버스|인지|데이터(?!\s?센터)|포|분석)|"
    r"알파벳\s?(?:순(?!이익|손실|매출|현금|자산|부채)|대문자|소문자)|"
    r"아마존\s?(?:강(?=$|[\s?!.,은이가을의물에])|우림|열대|밀림|정글)"
)
WEIGHTY = re.compile(
    r"중요|주요|핵심|굵직|(?:제일|가장)\s*큰\s*(?:소식|뉴스)|"
    r"(?:경제|경기|시장).{0,6}(?:어때|안\s?좋|좋아|나빠|어떄|어떤가|상황|분위기|흐름|돌아가)"
)
# A bare follow-up about these goes to the company the conversation is about. "경기 침체 위험은?" has
# its own subject, so the topic must open the question.
FIRM_TOPIC = re.compile(
    r"^(?:그럼|그러면|그래서|거기)?\s*(?:무슨|어떤|주요|가장\s?큰|제일\s?큰)?\s*"
    r"(?:사업|경쟁|위험|리스크|매출|실적|공시|제품|공장|본사|직원|돈\s?(?:을\s?)?(?:벌|버))"
    r"(?!.*(?:지표|주문|고용|경기|미국|정부|업계))"
)
TERM = re.compile(r"(?:뭐야|뭔데|뭐예요|무슨\s?뜻|뜻이)")


def leans_on_context(text: str) -> bool:
    """A question too short to have its own subject, like "직원 수는?". A term question is not one."""
    return len(re.sub(r"[\s?!.~]", "", text)) <= 8 and not TERM.search(text)


FIRM_NEWS = re.compile(r"빅\s?테크|(?:기업|회사)(?:들)?\s?(?:소식|뉴스)")
_CAN = r"(?:할|볼|도와줄|알려줄|물어볼|찾아볼)\s?수\s?있"
ABILITY = re.compile(
    r"^(?:그럼|그러면|그래서|여기서?|지금|넌|너는|너|이거)?\s*(?:"
    rf"(?:어떤|무슨|어느)\s?(?:기업|회사)(?:들)?[을를이은는]?\s*"
    rf"(?:{_CAN}\S*|다(?:루|뤄)\S*|지원(?:해|하나|하니|돼|되나)\S*|있어\S*)|"
    rf"(?:뭘|뭐|뭐를|무엇을)\s?(?:{_CAN}\S*|물어보면\s?\S*)|"
    rf"{_CAN}는\s?(?:게|건|거)\s?뭐\S*|"
    r"이\s?(?:서비스|앱|사이트)(?:는|가)?\s*(?:뭐|뭘)\s?하는\s?\S*"
    r")\s*[?!.~]*$"
)
# "두 번째 거" points into the last answer, so the days that answer was about still count.
ORDINAL = re.compile(r"(?:첫|두|세|네|마지막|\d)\s?(?:번째|번)")
THAT_FIRM = re.compile(r"(?<![가-힣])(?:그|이|저|해당)\s?(?:회사|기업)")


def companies(text: str, rows) -> tuple:
    """The covered companies named in the text, in the order of the table."""
    text = OTHER_WORDS.sub(" ", text.casefold())

    def named(row):
        names = {row["ticker"], row["name_ko"], row["name_en"], *ALIASES.get(row["ticker"], ())}
        for name in (name.casefold() for name in names if name):
            edge = "a-z0-9" if name.isascii() else "가-힣"
            after = rf"(?![{edge}])" if name.isascii() else ""  # 애플은, 애플이랑
            if re.search(rf"(?<![{edge}]){re.escape(name)}{after}", text):
                return True
        return False

    return tuple(row for row in rows if named(row))


@dataclass(frozen=True)
class Period:
    label: str
    start: date
    end: date

    def holds(self, at: str) -> bool:
        """The screen shows Korean time, but an answer writes the date of the original release."""
        moment = time_of(at)
        return any(
            self.start <= day <= self.end for day in (moment.date(), moment.astimezone(KST).date())
        )


_YEAR = r"(?:(?<!\d)(\d{4}|\d{2})년\s*|(재작년|작년|지난해|올해|내년)\s*)?(?<!\d)"
_SIDE = r"(?:\s*(이후|부터|이전|까지|전(?=에|\s|[?.!,]|$)(?!\s?세계)))?"
_DAY = re.compile(_YEAR + r"(\d{1,2})월\s*(\d{1,2})일" + _SIDE)
_MONTH = re.compile(_YEAR + r"(\d{1,2})월(?!\s*\d|물|\s*인도)" + _SIDE)
_RANGE = re.compile(
    _YEAR + r"(\d{1,2})월(?:\s*(\d{1,2})일)?\s*(?:부터|에서|~|-)\s*"
    r"(?:(\d{1,2})월\s*(?:(\d{1,2})일)?|(\d{1,2})일)(?:\s*까지)?"
)
# "12월 24일, 25일" names its second day without the month.
_ALSO = re.compile(r"\s*(?:,|이?랑|하고|[과와]|및)\s*(\d{1,2})일(?!\s*(?:간|동안|이내|안에|만에|유예))")
_AGO = {"재작년": 2, "작년": 1, "지난해": 1, "올해": 0, "내년": -1}
_NAMED = (
    (re.compile(r"그저께|그제"), "그저께", 2),
    (re.compile(r"어제"), "어제", 1),
    (re.compile(r"오늘(?!날)|금일"), "오늘", 0),
)


def _month(year, month):
    start = date(year, month, 1)
    return start, (start + timedelta(days=31)).replace(day=1) - timedelta(days=1)


def _several(found, year_of, today):
    """One period over every day or month a comparison names. None when they lie far apart."""
    spans, labels, last = [], [], None
    for match in found:
        digits, word, month, *day, _ = match.groups()
        year, named = year_of(digits, word)
        month = int(month)
        if not named and last:  # "작년 11월이랑 12월" names the year once.
            year = last[0] + (month < last[1])
        days = [int(day[0])] if day else []
        at = match.end()
        while days and (also := _ALSO.match(match.string, at)):
            days.append(int(also[1]))
            at = also.end()
        labels.append(match.string[match.start() : at].strip())

        def dated(year, month=month, days=days):
            if days:
                return date(year, month, min(days)), date(year, month, max(days))
            return _month(year, month)

        span = dated(year)
        if span[0] > today and not named and not last:
            span = dated(year - 1)
        if span[0] > today:
            return None
        if named or last:
            last = span[0].year, month
        spans.append(span)
    spans.sort()
    if any(b[0] - a[1] > timedelta(days=31) for a, b in pairwise(spans)):
        return None
    end = min(max(end for _, end in spans), today)
    return Period(", ".join(labels), spans[0][0], end)


def period(text: str, today: date | None = None) -> Period | None:
    """The days a question asks about. None when it names none, or only future ones."""
    today = today or datetime.now(KST).date()

    def years(digits, word):
        """The year, and whether the question named it."""
        if digits or word:
            if digits:
                return int(digits) + 2000 * (len(digits) == 2), True
            return today.year - _AGO[word], True
        return today.year, False

    try:
        if found := _RANGE.search(text):
            digits, word, month, day, last_month, last_day, same_month_day = found.groups()
            year, named = years(digits, word)
            month, last_month = int(month), int(last_month or month)
            start = date(year, month, int(day or 1))
            if start > today and not named:
                year -= 1
                start = date(year, month, int(day or 1))
            year += last_month < month
            last = last_day or same_month_day
            end = date(year, last_month, int(last)) if last else _month(year, last_month)[1]
            return (
                None
                if start > today or end < start
                else Period(found[0].strip(), start, min(end, today))
            )
        for pattern in (_DAY, _MONTH):
            if not (found := pattern.search(text)):
                continue
            every = list(pattern.finditer(text))
            also = pattern is _DAY and _ALSO.match(text, found.end())
            if (len(every) > 1 or also) and not any(m.groups()[-1] for m in every):
                return _several(every, years, today)
            digits, word, month, *day, side = found.groups()
            if side in ("이전", "까지", "전"):
                return None
            year, named = years(digits, word)
            if day:
                start = end = date(year, int(month), int(day[0]))
            else:
                start, end = _month(year, int(month))
            if start > today and not named:  # "11월" asked in January is last November.
                start = start.replace(year=start.year - 1)
                end = start if day else _month(start.year, start.month)[1]
            if start > today:
                return None
            return Period(found[0].strip(), start, min(today if side else end, today))
    except (ValueError, OverflowError):
        return None
    if re.search(r"(?:지난|저번)\s?주(?!말)", text):
        start = today - timedelta(days=today.weekday() + 7)
        return Period("지난주", start, start + timedelta(days=6))
    if re.search(r"이번\s?주(?!말)|금주", text):
        return Period("이번 주", today - timedelta(days=today.weekday()), today)
    if re.search(r"(?:지난|저번)\s?달", text):
        end = today.replace(day=1) - timedelta(days=1)
        return Period("지난달", end.replace(day=1), end)
    if re.search(r"이번\s?달|이달", text):
        return Period("이번 달", today.replace(day=1), today)
    for pattern, label, ago in _NAMED:
        if pattern.search(text):
            return Period(label, today - timedelta(days=ago), today - timedelta(days=ago))
    return None
