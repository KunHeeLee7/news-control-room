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


# Specific decisions outrank background subjects ("appeal over merger", "sales of").
_COURT_DECISION = _pattern(
    r"(?:court|judge) (?:dismisses|upholds|rejects|certifies|denies|grants) "
    r"(?:(?:a|an|the|patent|interlocutory|class|transfer) ){0,3}"
    r"(?:appeal|motion|petition|judgment|lawsuit|claim|injunction|settlement)"
    r"|(?:court|judge) issues (?:a )?(?:new )?ruling"
    r"|(?:jury|court|judge) awards \$[\d,.]+.{0,24} (?:in )?damages"
)
_SALES_RULE = _pattern(
    r"(?:regulator|watchdog|agency|government|commission|administration|ftc|fda|epa) "
    r"(?:(?:bans|restricts|suspends) (?:the )?sales? of"
    r"|(?:imposes|announces|lifts) (?:a )?ban on sales?"
    r"|(?:announces|orders|opens) (?:a )?review of .{0,40}\b(?:rules?|regulations?|restrictions?))"
)
_BUSINESS_SALE = _pattern(
    r"(?:sells|divests|completes (?:the )?sale of|agrees to sell) "
    r"(?:its |the |a )?(?:[^\W\d_][\w-]* ){0,3}"
    r"(?:stake in|(?:division|subsidiary|business|unit|assets)"
    r"(?=[.,:;!?]|$| (?:to|for|in|after|as|amid|and|at|worth|following)\b))"
)
_DISRUPTION = _pattern(
    r"(?:airlines?|carriers?|airways|airports?) (?:cancel(?:s|l?ed)?|ground(?:s|ed)?) "
    r"(?:(?:more than|over|nearly) )?(?:[1-9][\d,]*|all|hundreds of|thousands of) flights"
    r"|(?:[1-9][\d,]*|hundreds of|thousands of) flights (?:are |were )?(?:cancelled|canceled|grounded)"
)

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
        r"earnings (?:results|beat|miss|rise|fall|release)|(?:revenue|profit|net income|eps) of"
        r"|sales of (?:(?:usd|eur|gbp|jpy) |[$€£¥] ?)?\d[\d,.]*(?:[kmbt]|bn)?"
        r"|(?:revenue|profit|net income|sales|eps) (?:rise[s]?|surge[s]?|drop[s]?|jump[s]?|fall[s]?|grew|growth|decline[s]?|up|down|beat[s]?|miss(?:es)?)|(?:reports?|posts?|releases?) .{0,35}(?:results|profit|loss|revenue|earnings)|results of operations"
    ),
    "guidance": _pattern(
        r"(?:raises?|cuts?|withdraws?|revises?|lowers?|reaffirms?) .{0,35}(?:outlook|guidance|forecast)"
    ),
    "workforce": _pattern(
        r"layoffs?|lays? off|(?:eliminates?|cuts?) .{0,35}(?:jobs|workforce|staff)|restructuring plan"
    ),
    "leadership": _pattern(
        r"(?:ceo|cfo|chief executive|chief financial officer) (?:\w+ ){0,4}(?:resigns?|retires?|steps down|departs?)|(?:appoints?|names?|hires?) .{0,45}(?:ceo|cfo|chief executive|chief financial officer)"
        r"|(?:appoints?|names?|hires?) (?:[\w'-]+ ){1,5}(?:head|director) of [\w-]+"
    ),
    "cyber": _pattern(r"data breach|cyberattack|cybersecurity incident|ransomware attack"),
    "legal": _pattern(
        r"sues?|sued|lawsuits?|suit claims|indicts?|settles?|(?:court|judge) .{0,50}(?:rules?|bans?|banned|orders?|blocks?)|fines?|antitrust|file[s]? charges"
        r"|(?:agrees to pay|must pay|pays|ordered to pay) \$[\d,.]+.{0,32} "
        r"(?:fines?|penalt(?:y|ies)|damages|safety violations?)"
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
# A place abbreviation or unrelated place name is too weak on its own.
# Only use a spelled-out place near an actor and its action, or a disrupted airport.
_PLACE = (
    r"(?:Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Hawaii|"
    r"Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|"
    r"Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|"
    r"New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|"
    r"South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington State|"
    r"West Virginia|Wisconsin|Wyoming|Los Angeles|Chicago|Dallas|Boston)"
)
_LOCAL_ACTOR = _pattern(
    _PLACE + r"(?:-based)? (?:insurer|bank|lender|broker|broadcaster|firm|company|manufacturer|"
    r"airline|carrier|retailer|utility|court|jury|judge|regulator|agency|watchdog)"
    r" (?=acquires?|agrees|buys|sells|divests|completes|sues|settles|appoints|names|"
    r"awards|orders|certifies|denies|dismisses|upholds|issues|rejects|grants|imposes|"
    r"bans|restricts|announces|cancels|grounds|pays)\b"
)
_LOCAL_AIRPORT = _pattern(r"(?:at|from) " + _PLACE + r" (?:international )?airport")
_REPRINT = _pattern(
    r"reprint|repost(?:ed)?|recap|retrospective|year in review|from the archives|"
    r"previously (?:reported|announced)|(?:discuss(?:es|ing)?|revisit[s]?|recall[s]?) "
    r"(?:last (?:week|month|year)'s|yesterday's)|(?:decided|announced|issued|reported) "
    r"(?:last (?:week|month|year)|yesterday)|(?:last (?:week|month|year)|yesterday)(?=[.!]?$)"
)
_PRIVATE_CASE = _pattern(
    r"divorce|custody (?:case|dispute)|(?:private property|family) dispute|sues (?:a |his |her )?neighbou?r"
)
_BUSINESS_CASE = _pattern(
    r"patents?|merger|acquisition|antitrust|bankruptcy|contract[s]?|corporate|securities|"
    r"stockholders?|shareholders?|company|firm|supplier|manufacturer|insurer|contractor|"
    r"lender|employer|retailer|business|bank|wages?|tariffs?|trade|tax|sales?|product"
)
_SALES_PITCH = _pattern(
    r"save (?:big|\d+% on)|while codes last|limited[ -]time offer|discount code|"
    r"lifetime (?:deal|licen[sc]e|plan)|"
    r"(?:get|grab|save) .{0,40}(?:% off|for (?:just |only )?\$)"
)
_HESITATION = _pattern(
    r"never|cannot|no (?:intentions?|longer|to)|no (?:sale|deal|merger|acquisition|layoffs?)|"
    r"(?:has|have|had|does|did|is|are|was|were|can|could|would|should)n't|"
    r"(?:weighs?|mulls?|plans? to|may|might) (?:a |an )?"
    r"(?:sell|sale|ban|cancel|divest|acquire|merge|impose|restrictions?|close|suspend|launch)"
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
    specific = [
        key
        for key, rule in (
            ("legal", _COURT_DECISION),
            ("policy", _SALES_RULE),
            ("mna", _BUSINESS_SALE),
            ("operations", _DISRUPTION),
        )
        if rule.search(title)
    ]
    others = [k for k, rx in ACTIONS.items() if k not in specific and rx.search(title)]
    return tuple(specific + others)


def screen(title: str) -> Decision:
    if not isinstance(title, str) or not title.strip() or len(title) > 600:
        return Decision("review", None, ())
    line = clean_title(title)
    mentions = tuple(k for k, m in _COMPANY.items() if m.search(line))
    action = next(iter(topics(line)), None)

    def verdict(kind):
        return Decision(kind, action, mentions)

    if _NOISE.search(line) or _SALES_PITCH.search(line):
        return verdict("promotion")
    if _OFFTOPIC.search(line):
        return verdict("other")
    if _FUND.search(line) and _PAYOUT.search(line):
        return verdict("fund_batch")
    if _CRYPTO.search(line) and action not in ("buyback", "legal", "policy", "insolvency"):
        return verdict("crypto")
    # A court denying a motion is an actual order. Other denials still require review.
    order = action == "legal" and _COURT_DECISION.search(line) is not None
    context = _COURT_DECISION.sub(" ", line) if order else line
    if (
        (order and not (mentions or _BUSINESS_CASE.search(line)))
        or _REVIEW.search(context)
        or _HESITATION.search(line)
        or _REPRINT.search(line)
        or (action == "legal" and _PRIVATE_CASE.search(line))
        or "?" in line
    ):
        return verdict("review")
    if not action:
        return verdict("market_only" if _MOVE.search(line) else "review")
    if not (
        mentions
        or _US.search(line)
        or re.search(r"\bUS\b", line)
        or _LOCAL_ACTOR.search(line)
        or (action == "operations" and _DISRUPTION.search(line) and _LOCAL_AIRPORT.search(line))
    ):
        return verdict("review")
    if action in ("indicator", "policy") and not (_RELEASE.search(line) or _SALES_RULE.search(line)):
        return verdict("review")
    return verdict("candidate")
