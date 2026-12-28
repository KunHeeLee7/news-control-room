"""Conservative checks shared by live judgments and historical company views."""

import re

# A shared subject (e.g. water shortage) is not a shared facility. Accept only
# an identifiable asset affected in the news and tied to the filer in the lead
# paragraph. Never take an asset identifier from model prose or a user question.
_LOCAL = re.compile(
    r"수력\s*발전|가뭄|(?<![가-힣])정전(?!기|협정)|전력\s*(?:공급\s*)?(?:부족|중단|차질)|용수\s*부족"
    r"|\b(?:hydropower|hydroelectric|drought|blackout|power outage)\b",
    re.IGNORECASE,
)
_ASSET = re.compile(
    r"데이터\s*센터|발전소|공장|사업장|공급\s*계약|전력\s*계약|"
    r"(?<![a-z])(?:data cent(?:er|re)|power plant|facility|factory|contract|agreement)(?![a-z])",
    re.IGNORECASE,
)
_ASSET_ID = re.compile(
    r"(?<![A-Za-z0-9-])[A-Za-z]{2,12}-\d{2,10}(?![A-Za-z0-9-])"
    r"|(?<![A-Za-z])(?:[A-Z][a-z]+ ){2,4}(?:Data Center|Power Plant)(?![A-Za-z])"
)
_FILER = re.compile(
    r"\b(?:we (?:own|operate|lease|signed|entered into)|our (?:facility|contract|plant|data center))\b"
    r"|당사.{0,35}(?:운영|소유|계약|임차)",
    re.IGNORECASE,
)
_NEGATED = re.compile(
    r"\b(?:not|no longer|never|expired|terminated|unaffected|unrelated)\b|"
    r"무관|제외|영향.{0,5}없|않|아니|만료|해지",
    re.IGNORECASE,
)
_DISRUPTION = re.compile(
    r"제한|중단|차질|정전|단전|감축|폐쇄|부족|outage|disrupt|curtail|suspend", re.IGNORECASE
)


def _assets(text, *conditions):
    for sentence in re.split(r"[.!?;\n]", text):
        if _NEGATED.search(sentence) or not all(rule.search(sentence) for rule in conditions):
            continue
        for match in _ASSET_ID.finditer(sentence):
            nearby = sentence[max(0, match.start() - 28) : match.end() + 28]
            if _ASSET.search(nearby):
                yield match[0].casefold()


def _local_exposure(news, filing):
    affected = set(_assets(news, _LOCAL, _DISRUPTION))
    return not affected.isdisjoint(_assets(filing, _FILER))


# Validate explicit assertions, allowing questions, conditional risks and
# uncertainty ("발생했는지는 확인되지 않았다"). This is not semantic entailment.
_IMPACT = re.compile(
    r"(?:(?:피해|손실|손해|타격)(?:이|가|을|를)?(?:발생|확정|확인|입|봤|받)|"
    r"(?:매출|이익|수익|판매량|구매량)(?:이|가|은|는)?(?:감소|급감|하락)|"
    r"(?:공장|생산|조업|운영)(?:이|가|은|는)?중단)"
    r"(?:됐|했|되었|하였|한것으로확인됐|었|았)?(?:습니다|어요|다(?!고|는)|으며|합니다|됩니다)"
)


_STEM = re.compile(
    r"(피해|손실|손해|타격|매출|이익|수익|판매량|구매량|공장|생산|조업|운영)(?:이|가|을|를|은|는)?"
    r"(발생|확정|확인|입|봤|받|감소|급감|하락|중단)"
)
# After the stem: denied, asked about or only possible.
_UNSURE = r"(?!(?:하|되)?지(?:는|도)?않|(?:했|됐|되었|하였|었|았)?(?:는지|을수|을지)|여부|할|될|하면|되면|을수|을지)"


def asserts_impact(text):
    return bool(_IMPACT.search("".join(text.split())))


def adds_impact(text, said):
    """True when a recap asserts a loss that none of the earlier answers asserted."""
    said = ["".join(part.split()) for part in said]
    for m in _IMPACT.finditer("".join(text.split())):
        stem = _STEM.match(m[0])
        same = rf"{stem[1]}(?:이|가|을|를|은|는)?{stem[2]}{_UNSURE}"
        if not any(re.search(same, part) for part in said):
            return True
    return False


def review_issue(event, part, reason, unknown):
    """Only for indirect records. Preserve the original evidence for audit/restore."""
    news = event.title_ko + "\n" + event.summary_ko
    if _LOCAL.search(news) and not _local_exposure(news, part.text):
        return "missing_local_exposure"
    if asserts_impact(reason) or asserts_impact(unknown):
        return "unverified_impact"

    # A revised meeting calendar doesn't announce a rate decision. A hold
    # likewise doesn't substantiate a claim that this decision raised rates.
    if re.search(r"금리\s*(?:인상|상승|인하|하락)(?![이가]?\s*아니)", reason):
        if re.search(r"금리[^.!?\n]{0,18}(?:동결|유지)", news):
            return "rate_mismatch"
        if (
            re.search(r"연방공개시장위원회|연준|연방준비제도|FOMC", news, re.IGNORECASE)
            and re.search(r"일정|개최일", news)
            and not re.search(r"금리.{0,10}(?:인상|인하)", news)
        ):
            return "meeting_only"
    return None
