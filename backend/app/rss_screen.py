"""Conservative English headline triage for the aggregate-only RSS experiment."""

import re
import unicodedata
from dataclasses import dataclass

from .supply_audit import COMPANIES

# A title mention is not a relevance judgment or an identifier for a filing.
_NAMES = {
    "AAPL": r"apple(?!\s+(?:pie|juice|cider|harvest|growers?|orchard|fruit|prices?)\b)",
    "MSFT": r"microsoft",
    "NVDA": r"nvidia",
    "AMZN": r"amazon(?!\s+(?:rainforest|river|basin|jungle)\b)",
    "GOOGL": r"google|alphabet(?!\s+(?:soup|letters)\b)|goog",
    "META": r"meta platforms|facebook|meta(?![- ](?:analysis|data|study)\b)",
    "TSLA": r"tesla",
    "AMD": r"advanced micro devices",
    "AVGO": r"broadcom",
    "NFLX": r"netflix",
}
_COMPANY = {
    key: re.compile(rf"\b(?:{_NAMES[key]}{'|' + key if key != 'META' else ''})\b", re.IGNORECASE)
    for key in COMPANIES
}


def _pattern(expr):
    return re.compile(rf"\b(?:{expr})\b", re.IGNORECASE)


# Tested in order. Actions take precedence over the accompanying share-price reaction.
ACTIONS = {
    "split": _pattern(r"(?:reverse )?(?:stock|share) split|split(?:s|ting)? (?:its )?(?:shares|stock)"),
    "buyback": _pattern(
        r"(?:share|stock) repurchas(?:e|es|ed)|repurchas(?:es|ed|ing).{0,55}\b(?:shares|stock)|buybacks?|buys back"
    ),
    "dividend": _pattern(
        r"(?:declares?|raises?|cuts?|suspends?|announces?|increases?) .{0,60}dividends?"
    ),
    "insolvency": _pattern(r"bankruptcy|files? for chapter 11|receivership"),
    "mna": _pattern(
        r"acquir(?:e|es|ed|ing)|acquisitions?|mergers?|takeovers?|agrees to buy|completes purchase"
    ),
    "financing": _pattern(
        r"credit (?:line|facility)|receivables? (?:sale )?facility|raises? \$[\d,.]+|financing agreement|debt offering|issues? .{0,30}bonds"
    ),
    "earnings": _pattern(
        r"earnings (?:results|beat|miss|rise|fall|release)|(?:revenue|profit|net income|sales|eps) (?:of|rise[s]?|surge[s]?|drop[s]?|jump[s]?|fall[s]?|grew|growth|decline[s]?|up|down|beat[s]?|miss(?:es)?)|(?:reports?|posts?|releases?) .{0,35}(?:results|profit|loss|revenue|earnings)|results of operations"
    ),
    "guidance": _pattern(
        r"(?:raises?|cuts?|withdraws?|revises?|lowers?|reaffirms?) .{0,35}(?:outlook|guidance|forecast)"
    ),
    "workforce": _pattern(
        r"layoffs?|lays? off|(?:eliminates?|cuts?) .{0,35}(?:jobs|workforce|staff)|restructuring plan"
    ),
    "leadership": _pattern(
        r"(?:ceo|cfo|chief executive|chief financial officer) (?:\w+ ){0,4}(?:resigns?|retires?|steps down|departs?)|(?:appoints?|names?|hires?) .{0,45}(?:ceo|cfo|chief executive|chief financial officer)"
    ),
    "cyber": _pattern(r"data breach|cyberattack|cybersecurity incident|ransomware attack"),
    "legal": _pattern(
        r"sues?|sued|lawsuits?|suit claims|indicts?|settles?|(?:court|judge) .{0,50}(?:rules?|bans?|banned|orders?|blocks?)|fines?|antitrust|file[s]? charges"
    ),
    "policy": _pattern(
        r"export (?:controls?|restrictions?|curbs?|ban)|tariffs?|minimum wage|imposes? sanctions|cuts? (?:interest )?rates|raises? (?:interest )?rates|(?:keeps?|holds?) (?:interest )?rates (?:steady|unchanged)"
    ),
    "indicator": _pattern(
        r"(?:consumer|producer) price index|inflation|payrolls?|jobless claims|unemployment rate|manufacturing index|trade deficit|retail sales|housing starts|gdp|cpi|ppi"
    ),
    "operations": _pattern(
        r"resumes? (?:\w+ ){0,3}(?:production|output|operations)|halts? production|opens? .{0,24}(?:plant|factory)|recalls? \d[\d,]*|wins? .{0,50}contract|signs? .{0,45}(?:agreement|partnership|contract)|announces? .{0,45}partnership|caps? withdrawals"
    ),
    "product": _pattern(
        r"unveils?|launches?|discontinues?|rolls out|to disable|removes? .{0,30}feature"
    ),
}

_US = _pattern(
    r"united states|u\.s\.?a?|american|federal reserve|(?:dallas|chicago|atlanta|new york|philly|boston) fed|wall street|nasdaq|nyse|u\.s\. treasury|ftc|fomc|s&p 500|pentagon|white house"
)
_NOISE = _pattern(
    r"advertorial|sponsored|paid content|investor alert|class action alert|investor deadline|coupon|promo code|clearance sale|black friday|shop now|price prediction|stocks? to (?:buy|sell)|buy now|top picks|best .{0,35}stocks? to|should (?:i|you|we) (?:buy|sell)|price target|rating (?:reiterated|maintained)|overweight rating"
)
_REVIEW = _pattern(
    r"expect(?:s|ed)?|predicted|could|would|might|may (?:be|buy|sell|acquire|cut|raise)|rumou?rs?|reportedly|unconfirmed|rules? out|ruled out|avoid(?:s|ed|ing)?|speculat\w*|prediction|opinion|preview|denies?|denied|no plans?|not|won't|considers?|explores?|in talks|what if|why you should"
)
_CRYPTO = _pattern(r"bitcoin|ethereum|xrp|dogecoin|crypto|btc|eth")
_MOVE = _pattern(
    r"shares?|stock|rallies|rallying|movers|52-week|surges?|falls?|sliding|plunges?|gains?|jumps?|slips?|drops?|price|highs?|futures"
)
_PAYOUT = _pattern(r"dividends?|distributions?|payout")
_FUND = _pattern(r"etf|wisdomtree|corgi|yieldmax|index fund|mutual fund")
_OFFTOPIC = _pattern(
    r"coupon|horseracing|recipe|cookbook|how to|gift guide|oscar awards|movie review|box office|playoffs?|fantasy football|episodes?|wallpaper|shopping deals?|troubleshoot|tips and tricks"
)
_RELEASE = _pattern(
    r"rise[s]?|fall[s]?|drop(?:s|ped)?|declin(?:e|es|ed)|increase[ds]?|grew|grows?|up|down|slips?|widens?|narrows?|hits?|reaches?|reports?|shows?|flat|steady|holds?|unchanged|estimates?|accelerates?|slow[s]?|jumps?|beats?|miss(?:es)?|surge[s]?|cut[s]?|raise[s]?|imposes?|announces?|approves?|bans?|blocks?|takes effect|signs?|removes?|passes?|issues?"
)


@dataclass(frozen=True, slots=True)
class Decision:
    kind: str
    topic: str | None
    mentions: tuple[str, ...]


def clean_title(title):
    return " ".join(unicodedata.normalize("NFKC", title).replace("’", "'").split())


def topics(title: str) -> tuple[str, ...]:
    return tuple(key for key, regex in ACTIONS.items() if regex.search(title))


def screen(title: str) -> Decision:
    if not isinstance(title, str) or not title.strip() or len(title) > 600:
        return Decision("review", None, ())
    line = clean_title(title)
    mentions = tuple(k for k, m in _COMPANY.items() if m.search(line))
    action = next(iter(topics(line)), None)

    def verdict(kind):
        return Decision(kind, action, mentions)

    if _NOISE.search(line):
        return verdict("promotion")
    if _OFFTOPIC.search(line):
        return verdict("other")
    if _FUND.search(line) and _PAYOUT.search(line):
        return verdict("fund_batch")
    if _CRYPTO.search(line) and action not in ("buyback", "legal", "policy", "insolvency"):
        return verdict("crypto")
    if _REVIEW.search(line) or "?" in line:
        return verdict("review")
    if not action:
        return verdict("market_only" if _MOVE.search(line) else "review")
    if not (mentions or _US.search(line) or re.search(r"\bUS\b", line)):
        return verdict("review")
    if action in ("indicator", "policy") and not _RELEASE.search(line):
        return verdict("review")
    return verdict("candidate")
