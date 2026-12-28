"""Version 11. Re-rank only verified, point-in-time filing paragraphs."""

import re

from . import grounding, indirect

VERSION = 11
# Distinguish a subsidiary from the listed issuer, and a brand from an actor.
ALIASES = {"META": ("Meta",), "GOOGL": ("Google",), "AMZN": ("AWS",), "AMD": ("AMD",)}
SUBSIDIARIES = {"GOOGL": ("Alphabet", "Google")}


def enrich(db, event):
    from .match_store import _mention

    if event.official_context or event.ticker not in ALIASES:
        return event
    with db.transaction() as c:
        row = c.execute(
            """SELECT a.body_text FROM articles a JOIN event_versions v
          ON a.id=v.article_id AND a.event_id=v.event_id WHERE a.id=? AND v.event_id=?
          AND v.revision=? AND a.source_kind='official' AND a.state='done'
          AND v.prompt_version IN ('news-card-v4','news-card-v5')""",
            (event.article_id, event.event_id, event.revision),
        ).fetchone()
    if row and row[0]:
        for alias in ALIASES[event.ticker]:
            # Avoid "meta-analysis", metadata, filenames, or generic lowercase English terms.
            pattern = r"(?<![\w-])" + re.escape(alias) + r"(?![\w-]|\s+analysis\b)"
            m = re.search(pattern, row[0])
            if m:
                passage = _mention(row[0], alias, position=m.start())
                if passage:
                    return event.model_copy(update={"official_context": passage})
    return event


def subsidiary_only(event):
    if event.ticker not in SUBSIDIARIES:
        return False
    parent, child = SUBSIDIARIES[event.ticker]
    source = " ".join((event.title_ko, event.summary_ko, event.official_context or ""))
    return bool(
        re.search(r"\b" + child + r"\b|구글", source, re.IGNORECASE)
        and not re.search(r"\b" + parent + r"\b|알파벳", source, re.IGNORECASE)
    )


# Small bilingual concept map. Extract signals only from the current article,
# never from a filing alone. Leave unrelated topics in vector relevance order.
CONCEPTS = {
    "immigration": (
        r"immigration|foreign (?:labor|employees)|labor certification|외국인 (?:노동|인력)|이민법|영주권",
        r"immigration|internationally.{0,25}restrict|work visa",
    ),
    "staff": (
        r"인력|노동 시장|노동시장|채용|workforce|labor market|recruit",
        r"\btalent\b|recruit|workforce|skilled (?:employees|personnel|workers)|hiring|human capital|headcount",
    ),
    "cloud": (
        r"\bAWS\b|cloud infrastructure|클라우드|데이터센터",
        r"\baws\b|amazon web services|cloud (?:computing|services|infrastructure)|data ?centers?",
    ),
    "datacenter": (
        r"\bdata\s*cent(?:er|re)s?\b|데이터\s*센터",
        r"\bdata\s*cent(?:er|re)s?\b|데이터\s*센터",
    ),
    "power": (
        r"megawatts?|power capacity|electricity|전력",
        r"electricity|power (?:supply|capacity)|energy (?:cost|supply)",
    ),
    "chip": (
        r"semiconductor|반도체|\bGPUs?\b",
        r"semiconductor|\bgpus?\b|accelerator|advanced chips?|반도체",
    ),
    "trade": (
        r"관세|무역|tariff|export control|수출 통제",
        r"tariff|import duties|export controls?|trade restrictions?|수출",
    ),
}


def focus(event):
    source = " ".join((event.title_ko, event.summary_ko, event.official_context or ""))
    return {key for key, (pattern, _) in CONCEPTS.items() if re.search(pattern, source, re.IGNORECASE)}


def topics(text, keys):
    return {k for k in keys if re.search(CONCEPTS[k][1], text, re.IGNORECASE)}


def fragment(text):
    return text.rstrip().endswith((":", ";")) or bool(
        re.search(r"\bserved as (?:CEO|CFO|director)\b", text, re.IGNORECASE)
    )


def staffing(text):
    # Require a workforce action and its object in the same sentence. A stray
    # "hiring" in a list of operational disruptions is not an explanation.
    action = r"\b(?:attract\w*|retain\w*|train\w*|recruit\w*|hire|hiring|invest\w*|increas\w*|shortages?|competition for)\b"
    people = r"\b(?:talent(?:ed)?|employees|personnel|workforce|workers|headcount|human capital)\b"
    for sentence in re.split(r"[.!?;]\s+", text):
        if re.search(r"\bpercent\b|%", sentence, re.IGNORECASE):
            continue
        if re.search(
            action + ".{0,90}" + people + "|" + people + ".{0,60}" + action, sentence, re.IGNORECASE
        ):
            return True
    return False


def gpu_project(keys):
    return {"datacenter", "chip"} <= keys


def rank(event, dense, eligible, limit):
    keys = focus(event)
    if not keys:
        return dense
    weights = {
        "immigration": 10,
        "cloud": 8,
        "staff": 5,
        "power": 4,
        "datacenter": 6,
        "chip": 4,
        "trade": 2,
    }
    order = {(p.document_id, p.part_id): i for i, p in enumerate(dense)}

    def score(p):
        text = p.text
        n = order.get((p.document_id, p.part_id))
        s = 0 if n is None else 3 / (n + 1)
        if fragment(text):
            return s - 20
        hits = topics(text, keys)
        s += sum(weights[k] for k in hits)
        if hits and len(text) > 150:
            s += 1
        if (
            "cloud" in hits
            and re.search(r"\bAWS\b", text)
            and re.search("services|infrastructure", text, re.IGNORECASE)
        ):
            s += 4
        if "staff" in keys:
            s += 7 if staffing(text) else -5
        if gpu_project(keys) and gpu_project(hits):
            s += 6
        if "staff" in hits and re.search(
            r"\bAI\b|artificial intelligence|superintelligence", text, re.IGNORECASE
        ):
            s += 2
        return s

    # Keep at least two semantic hits so a keyword match cannot entirely replace retrieval.
    leaders = sorted(eligible, key=score, reverse=True)[: max(0, limit - 2)]
    result = list(leaders)
    for p in dense:
        if p not in result:
            result.append(p)
    return sorted(result[:limit], key=score, reverse=True)


def prompt(event, parts):
    instruction = (
        "회사명 약칭은 문맥에서 확인하세요. 기관의 창립 파트너 명단과 참여 약속은 역할 근거입니다. "
        "선택 문단은 해당 역할과 맞는 구체적 사업이나 위험을 설명해야 합니다. "
        "위험 목록 도입부, 임원 약력, 직원 비율, 무역과 기술 분야 일치만으로는 부족합니다. "
        "뉴스에 적용 대상이나 구체적인 변화가 없으면 간접으로 연결하지 마세요. "
        "영향이 불명확할 때 unknown_ko에는 실제 영향은 확인되지 않았습니다. 라고만 쓰세요. "
        "두 문장에 슬래시나 괄호, 각주, 특수문자, 한자, 링크를 쓰지 마세요.\n"
    )
    keys = focus(event)
    if "staff" in keys:
        instruction += "노동시장 사건에서는 인재 채용·훈련·유지나 인력 투자 계획을 직접 설명하는 문단을 우선하세요. 재난 목록과 기술 소개만으로는 부족합니다.\n"
    if gpu_project(keys):
        instruction += "데이터센터용 반도체 사업을 구체적으로 설명한 문단을 고르세요. 일반적인 관세 설명은 근거가 아닙니다.\n"
    if subsidiary_only(event):
        instruction += "뉴스에는 자회사 Google이 나옵니다. 모회사 Alphabet이 직접 참여했다고 쓰지 마세요. 자회사와 모회사 연결 근거가 없으면 보류하세요.\n"
    return instruction + grounding.prompt(event, parts)


def issue(reply, event, part):
    if fragment(part.text):
        return "intro_only"
    if subsidiary_only(event):
        if reply.relation == "direct":
            return "subsidiary_only"
        if not re.search(r"\bGoogle\b", part.text) or not re.search(r"구글|Google", reply.reason_ko):
            return "subsidiary_unverified"
    keys = focus(event)
    if reply.relation == "direct":
        if "immigration" in keys and "immigration" not in topics(part.text, keys):
            return "missing_immigration_context"
        if "cloud" in keys and "cloud" not in topics(part.text, keys):
            return "missing_cloud_context"
        if gpu_project(keys) and not gpu_project(topics(part.text, keys)):
            return "missing_hardware_context"
        if "staff" in keys and not staffing(part.text):
            return "missing_staff_context"
        if (
            "staff" in keys
            and re.search("percent|%", part.text, re.IGNORECASE)
            and not re.search(
                r"recruit|talent|hiring|investment|training|retain", part.text, re.IGNORECASE
            )
        ):
            return "staff_statistics_only"
    elif reply.relation == "indirect":
        # A broad industry or technology alone never demonstrates a policy's scope.
        broad = r"초지능|인공\s*지능|super\s*intelligence|artificial intelligence"
        concrete = r"요금|면제|금지|제재|허가|관세|수출\s*통제|시설|license|ban\b|sanction|tariff|exempt"
        if re.search(broad, reply.news_span or "", re.IGNORECASE) and not re.search(
            concrete,
            " ".join((event.title_ko, event.summary_ko, event.official_context or "")),
            re.IGNORECASE,
        ):
            return "sector_only"
        return indirect.review_issue(event, part, reply.reason_ko, reply.unknown_ko)
    return None
