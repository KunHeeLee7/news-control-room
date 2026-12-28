"""Catch a wrong magnitude in an answer: $50 million written as 5억 달러.

An amount passes when a source states the same value. It fails when a source has the same digits at
another scale, or when no source has those digits. A bare number whose unit is unknown is accepted.
"""

import re
import unicodedata
from decimal import Decimal
from functools import lru_cache
from itertools import chain

# Atomic groups: filings hold long rows of numbers, and backtracking into them would take minutes.
_NUM = r"(?>\d+(?:,\d+)*(?:\.\d+)?|(?<!\d)\.\d+)"
_SCALE = {"thousand": 3, "k": 3, "million": 6, "mn": 6, "mm": 6, "m": 6}
_SCALE |= {"billion": 9, "bn": 9, "b": 9, "trillion": 12, "tn": 12, "t": 12}
_WORD = r"(?:(?:thousand|million|billion|trillion|bn|mn|mm|tn|[kmbt])(?![a-z]))"
_LINK = r"\s*(?:,\s*(?:and|or)?|to|and|or|through|-|~|–|—)\s*"
# One scale word can serve a range or a list: $1.5 to $2 billion.
_EN = re.compile(
    rf"(?:US)?\$\s*\(?{_NUM}\)?(?:[\s-]*{_WORD})?(?:{_LINK}(?:US)?\$\s*{_NUM}(?:[\s-]*{_WORD})?)*"
    rf"|(?:USD\s*{_NUM}(?:[\s-]*{_WORD})?)|{_NUM}(?:[\s-]*{_WORD})?[\s-]*(?:(?:U\.?S\.?\s*)?dollars?\b|달러)",
    re.IGNORECASE,
)
_EN_ITEM = re.compile(rf"({_NUM})\)?(?:[\s-]*({_WORD}))?", re.IGNORECASE)
_CENTS = re.compile(rf"({_NUM})[\s-]*cents?\b", re.IGNORECASE)
_KO = {"조": 12, "억": 8, "만": 4, "": 0}
_SMALL = {"천": 1000, "백": 100, "십": 10, "": 1}
# Every part except the last needs a unit, so a plain row of numbers is never read as one amount.
_PART = rf"{_NUM}\s*(?:[천백십]\s*[조억만]?|[조억만])"
_AMOUNT = rf"(?:{_PART}\s*)*{_NUM}\s*[천백십]?\s*[조억만]?"
_KOREAN = re.compile(
    rf"(?<![\d.,])({_AMOUNT})\s*(달러\s*)?(?:(?:~|-|–|에서|부터)\s*({_AMOUNT})\s*)?(?:미국\s*)?달러"
)
_ONE_UNIT = re.compile(rf"({_NUM})\s*([천백십]?\s*[조억만]?)")
_DENIED = re.compile(
    r"[^.!?\d]{0,15}?(?:아니|아닌|아닙|틀[린렸려]|맞지\s*않|잘못)|보다\s*(?:적|많|작|큰|크)"
)
_PERCENT = re.compile(
    rf"({_NUM})(?:{_LINK}{_NUM})*[\s|-]*(?:%|퍼센트|percent|basis points?|bps?\b)", re.IGNORECASE
)
_FRACTION = re.compile(r"(?<![\d/])(?:(\d+)[- ])?([1-9])/([248])(?![\d/])")
_TABLE = re.compile(r"(?:\bin|\$|\()\s*(thousand|million|billion)s?\b", re.IGNORECASE)
_YEAR = re.compile(r"(?:19|20)\d\d")
_UNITS = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]
_WORDS = {word: n for n, word in enumerate(_UNITS, 1)}
_TENS = ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
_WORDS |= {word: n * 10 for n, word in enumerate(_TENS, 2)}
_SHARES = {"half": 50, "quarter": 25, "third": 33, "double": 100}
_SPELLED = re.compile(
    rf"\b(?:({'|'.join(_UNITS)})[\s-]+hundred|({'|'.join(_TENS)})-({'|'.join(_UNITS)})|({'|'.join(_WORDS)}))"
    r"(?=[\s-]+(?:percent|thousand|million|billion|trillion|dollars?|cents?|basis)\b)",
    re.IGNORECASE,
)
_POINT = re.compile(
    r"\b(?:(three)[\s-]quarters|(?:an?\s|one[\s-])?(quarter|half))[\s-](?:of\s)?(?:an?\s)?(?=percentage[\s-]point)",
    re.IGNORECASE,
)
_ABOUT = re.compile(r"(?:약|대략|거의|around|about)\s*$")
_ABOUT_AFTER = re.compile(r"\s*(?:을|를|이|가|에|%)?\s*(?:이상|넘|가까|가량|정도|안팎|남짓|수준)")


def _value(text):
    return Decimal("0" + text.replace(",", ""))


def _korean(text):
    """3천5백만 is (3000 + 500) x 10,000, so small units add up before the large one applies."""
    total = section = Decimal(0)
    for number, small, big in re.findall(rf"({_NUM})\s*([천백십]?)\s*([조억만]?)", text):
        section += _value(number) * _SMALL[small]
        if big:
            total += section.scaleb(_KO[big])
            section = Decimal(0)
    return total + section


def _spelled(m):
    hundreds, tens, unit, word = (_WORDS.get((g or "").lower(), 0) for g in m.groups())
    return str(hundreds * 100 + tens + unit + word)


def _plain(text):
    text = re.sub("[\u2010\u2011\u2212]", "-", text)
    for sign, plain in ("¼", " 1/4"), ("½", " 1/2"), ("¾", " 3/4"):
        text = text.replace(sign, plain)
    # The Fed writes 3-1/2 percent, while Korean answers write 3.5%.
    text = _FRACTION.sub(lambda m: str(int(m[1] or 0) + Decimal(m[2]) / Decimal(m[3])), text)
    text = _POINT.sub(
        lambda m: "0.75 " if m[1] else "0.25 " if m[2].lower() == "quarter" else "0.5 ", text
    )
    text = _SPELLED.sub(_spelled, unicodedata.normalize("NFKC", text))
    return re.sub(r"(?<=\d)여\s*(?=[천백십조억만])", "", text)  # 10여억 is read as 10억.


def _found(text):
    """Yield (kind, value, start, end) for every amount with a recognised unit."""
    korean = list(_KOREAN.finditer(text))
    for m in _EN.finditer(text):
        if any(k.start() < m.start() and m.end() <= k.end() for k in korean):
            continue  # 5,000달러 inside 4만 5,000달러 is not an amount of its own.
        scale, scaled = 0, None
        for item in reversed(list(_EN_ITEM.finditer(m[0]))):
            value = _value(item[1])
            if item[2]:
                scale, scaled = _SCALE[item[2].lower()], value
            elif scaled is not None and ("," in item[1] or value > scaled):
                # $500,000 to $5 million is complete, while $3 and $2 billion may share the word.
                yield "$", value, *m.span()
                if "," in item[1]:
                    continue
            yield "$", value.scaleb(scale), *m.span()
    for m in _CENTS.finditer(text):
        yield "$", _value(m[1]) / 100, *m.span()
    for m in korean:
        first, own, last = m.groups()
        shared = _ONE_UNIT.fullmatch(last.strip()) if last else None
        # 15~20억 shares its unit. 5,000~1만 does not, because a range goes up.
        if (
            shared
            and not own
            and re.fullmatch(_NUM, first.strip())
            and _value(first.strip()) < _value(shared[1])
        ):
            first = first.strip() + shared[2]
        for part in filter(None, (first, last)):
            yield "$", _korean(part), *m.span()
    for m in _PERCENT.finditer(text):
        basis = 100 if re.search("basis|bps?$", m[0], re.IGNORECASE) else 1
        for number in re.findall(_NUM, m[0]):
            yield "%", _value(number) / basis, *m.span()


def claims(text: str) -> set[tuple[str, Decimal]]:
    return {(kind, value.normalize()) for kind, value, *_ in _found(_plain(text))}


def _digits(value):
    return value.normalize().as_tuple().digits


def _supported(kind, value, about, known, bare, units):
    same = [v for k, v in known if k == kind]
    if kind == "$":
        table = [n.scaleb(u) for n in bare for u in units]
        if value in table or (about and _near(value, table)):
            return True
    if value in same or (about and _near(value, same)):
        return True
    if any(_digits(v) == _digits(value) for v in same):
        return False  # The same digits at another scale. This is the error to catch.
    return any(_digits(n) == _digits(value) for n in bare)


def _near(value, sources):
    return any(v and abs(value - v) <= abs(v) * Decimal("0.05") for v in sources)


# The amount may still be growing: 3억 5천만에서 has no currency yet. English amounts start with $.
_OPEN = re.compile(
    r"(?:(?:약|대략|거의|최대|최소)\s*)?\$?\d(?:[\d,.\s천백십조억만여~–-]|에서|부터|미국)*$"
)


def settled(text: str) -> str:
    """Leave out a trailing number whose unit has not been written yet."""
    return _OPEN.sub("", text).rstrip()


@lru_cache(maxsize=32)
def _read(sources):
    """Everything the sources state. A live answer is checked many times against the same ones."""
    sources = [_plain(text) for text in sources]
    known = {(k, v.normalize()) for text in sources for k, v, *_ in _found(text)}
    numbers = chain.from_iterable(re.findall(_NUM, text) for text in sources)
    bare = {_value(n) for n in numbers if not _YEAR.fullmatch(n)}
    words = chain.from_iterable(re.findall("[a-z]+", text.lower()) for text in sources)
    names = _WORDS | _SHARES
    bare |= {Decimal(names[w]) for w in words if w in names}
    units = {_SCALE[u.lower()] for text in sources for u in _TABLE.findall(text)}
    return known, bare, units


def unsupported(answer: str, sources, question: str = "") -> bool:
    """True when an amount in the answer contradicts or is missing from every source."""
    known, bare, units = _read(tuple(sources))
    text = _plain(answer)
    checked = []
    for kind, value, start, end in _found(text):
        about = _ABOUT.search(text[:start]) or _ABOUT_AFTER.match(text, end)
        ok = _supported(kind, value, about, known, bare, units)
        checked.append(((kind, value.normalize()), ok, bool(_DENIED.match(text, end))))
    # An answer may repeat the asked amount to correct it: 5억 달러가 아니라 5천만 달러예요.
    asked = claims(question) if question else set()
    right = {claim[0] for claim, ok, _ in checked if ok}
    return any(
        not ok and not (denied and claim in asked and claim[0] in right) for claim, ok, denied in checked
    )
