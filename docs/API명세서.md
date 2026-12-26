# API 명세서

## 관심 기업용 추가 규격 [제안]

서버는 구현 전이다. 일반 뉴스와 질문 4개, 기업 조회 2개와 서버 상태 확인 1개를 설계한다. [화면](prd-관심기업브리핑.md#6-화면과-시연) · [기업별 판정과 근거](ERD.md)

| 요청 | 결과 |
|---|---|
| `GET /health` | [제안] 일반 목록을 읽을 수 있으면 200이다. 공시 검색 장애는 별도 상태로 표시한다. |
| `GET /companies` | 선택 가능한 기업의 `ticker`, `name_ko` 목록. 지원 목록 자체와 공시 확보 상태를 구분한다. |
| `GET /briefings?tickers=NVDA,AAPL` | `checked_at`, `items`, `analysis_status` 반환. 기업별 분석 결과를 재사용하며 전달된 티커만 필터링한다. |
| `POST /ask`에 선택 항목 `ticker` 추가 | 기업 연결 질문은 `event_id`와 `ticker`를 함께 받고 `evidence`를 추가한다. 일반 질문은 기존 `source`, `event_ids` 유지. |

**목록** — 로그인 없이 브라우저가 선택을 저장한다. 빈 선택은 `items: []`, 지원하지 않는 티커는 422, 반복 티커는 한 번만 처리한다. 사건마다 최신 카드 한 장에 선택 기업별 `matches`를 묶는다. 일반 목록의 중요도 필터와 별개로 검증된 낮은 점수 사건도 포함할 수 있다. 정렬은 최근 변경순을 제안한다.

**예시** — 아래 ID는 모양을 설명하기 위한 값이다. 실제 서비스는 저장된 출처에서 제목·날짜·URL을 복원한다.

```json
{
  "checked_at": "2026-12-26T08:00:00+09:00",
  "analysis_status": "ready",
  "items": [{
    "event_id": "export-rule-20231017",
    "revision": 1,
    "title_ko": "미국, 첨단 반도체 수출 통제 기준 변경",
    "matches": [{
      "ticker": "NVDA",
      "relation": "indirect",
      "reason_ko": "엔비디아는 일부 제품의 중국 수출 허가 요건을 공시에 적었다.",
      "unknown_ko": "새 기준이 어떤 제품에 적용되는지는 추가 확인이 필요하다.",
      "evidence": [
        {"kind":"event","article_id":17,"published_on":"2023-10-17","section":"pp. 1–2","label":"BIS 2023-10-17","url":"https://www.bis.gov/media/documents/2023.10.17-bis-press-release-acs-sme-rules-final-js.pdf"},
        {"kind":"filing","document_id":"nvda-fy23","part_id":"risk-01","published_on":"2023-02-24","section":"Item 1A","label":"NVIDIA FY2023 10-K · Item 1A","url":"https://www.sec.gov/Archives/edgar/data/1045810/000104581023000017/nvda-20230129.htm"}
      ]
    }]
  }]
}
```

- `relation`은 `direct` 또는 `indirect`다. 무관·미검증·이전 버전은 제외한다. `ready`는 판정 완료, `partial`은 일부 대기·보류, `unavailable`은 공시 조회 장애다. `partial`과 `unavailable`에서 빈 목록을 관련 소식 없음으로 표시하지 않는다. 장애일 때 일반 목록은 계속 제공한다.
- 기업 관련 답변의 `evidence`는 위와 같은 두 종류의 검증된 출처를 포함한다. 표시용 공개일 `published_on`은 원 출처 기준 날짜다. 근거 채택 여부는 서버에 보관된 정확한 공개 시각으로 확인한다. 근거가 없으면 답변을 보류하고 빈 배열을 반환한다. 자료 부족과 모델 장애(503)를 구분한다.
- 서버는 링크를 직접 생성한 모델 응답을 신뢰하지 않는다. 사건 ID와 버전, 기업, 공시 공개 시각, 문단을 확인한다. 티커만 보내고 사건 ID가 없으면 422로 처리하는 안이다.
- 맞춤 목록이 늦게 완성될 수 있으므로 목록을 열거나 새로 고칠 때 다시 조회한다. 일반 알림 시각을 근거 갱신 시각으로 간주하지 않는다.

## 일반 뉴스와 질문 규격

- 서버: FastAPI, 기본 주소 `http://localhost:8000`
- 상태: 설계. 아직 서버는 없고, 화면은 같은 모양의 예시 데이터로 움직인다. (`frontend/src/api/index.js`)
- 관련 문서: [기획서](prd-관심기업브리핑.md), [ERD](ERD.md), [로직 흐름도](로직흐름도.md)

## 공통 규칙

- 주고받는 형식은 JSON(UTF-8), 이름은 `snake_case`
- 시각은 시간대를 붙인 ISO 8601. 예: `2026-12-23T22:30:00+09:00`
- 주소에 시각을 넣을 때는 `+`를 `%2B`로 바꾼다. 그대로 두면 빈칸으로 읽힌다.
- 로그인은 없다. RNGD API 키는 서버의 `.env`에만 두고 응답에 넣지 않는다.
- 오류는 FastAPI 기본 모양을 쓴다: `{ "detail": "설명" }`

| 코드 | 뜻 |
|---|---|
| 200 | 성공. 찾은 것이 없어도 200이고 목록이 비어 있다. |
| 404 | 그 `id`의 소식이 없음 |
| 422 | 보낸 값의 형식이 틀림 |
| 503 | RNGD 모델이 답하지 않음 |

## 1. 소식 목록 `GET /events`

첫 화면을 열 때와 새 소식 알림에서 "보기"를 누를 때 부른다.

```json
{
  "checked_at": "2026-12-24T07:00:00+09:00",
  "fresh": [Event],
  "past": [Event],
  "major": [Event],
  "sources": [
    { "name": "미국 연준", "ok": false, "last_success_at": "2026-12-24T06:40:00+09:00" }
  ]
}
```

| 값 | 설명 |
|---|---|
| `checked_at` | 서버가 목록을 만든 시각. 다음 `GET /events/new`의 `since`로 쓴다. |
| `fresh` | 새 소식(발표 후 24시간 미만). 주요 소식 먼저, 그 안에서 화제성 높은 순 |
| `past` | 지난 소식. 최근 순 50개까지 |
| `major` | 주요 소식. 새 소식과 지난 소식을 합쳐 최근 순 10개까지 |
| `sources` | 출처별 수집 상태. 아직 한 번도 수집하지 못했으면 `last_success_at`은 `null`이다. "연준 자료를 불러오지 못했어요" 안내에 쓴다. 화면에는 서버 연결 때 추가한다. |

`major`의 소식은 `fresh`나 `past`에도 들어 있을 수 있다. 중요도 1~2점인 소식은 어느 목록에도 넣지 않는다.

## 2. 새 소식 확인 `GET /events/new?since=`

화면을 열어둔 동안 1분마다 부른다.

| 받는 값 | 필수 | 설명 |
|---|---|---|
| `since` | 예 | 마지막으로 받은 `checked_at` |

```json
{ "checked_at": "2026-12-23T22:31:00+09:00", "events": [Event] }
```

- `events`: `since` 뒤에 화면에 올라온 새 소식(중요도 3점 이상, 발표 후 24시간 미만). 없으면 `[]`
- 발표 시각이 아니라 **화면에 올라온 시각**(`events.changed_at`)으로 찾는다. 발표 시각으로 찾으면, 수집과 요약에 1분 넘게 걸린 소식이 알림에서 빠진다.

## 3. 소식 하나 `GET /events/{id}`

목록에서 빠진 소식을 주소로 바로 열거나 채팅에서 찾았을 때 부른다. `Event` 하나를 돌려준다. 저장만 한 소식도 돌려주고, 없으면 404다.

> FastAPI에서는 `/events/new`를 `/events/{id}`보다 먼저 등록해야 한다. 순서가 바뀌면 `new`를 `id`로 읽는다.

## 4. 질문 `POST /ask`

```json
{
  "question": "그럼 2분기는?",
  "event_id": null,
  "history": [
    { "question": "3분기 미국 경제성장률은?", "answer": "3분기 미국 실질 GDP는 연율 4.3% 늘었어요." }
  ]
}
```

| 보내는 값 | 필수 | 설명 |
|---|---|---|
| `question` | 예 | 1~500자 |
| `event_id` | 아니요 | 소식 상세에서 물으면 그 소식의 `id`. 전체 채팅이면 `null` |
| `history` | 아니요 | 같은 대화창에서 최근에 주고받은 말. 오래된 것부터 3개까지 **[제안]**. 없으면 `[]` |

```json
{
  "answer": "2026년 2분기 미국 실질 GDP는 연율 2.2% 늘었어요.",
  "source": {
    "source": "미국 경제분석국(BEA)",
    "label": "12월 23일 22:30 발표",
    "url": "https://www.bea.gov/..."
  },
  "event_ids": ["gdp"]
}
```

| 받는 값 | 설명 |
|---|---|
| `answer` | 한국어 답변. 근거가 없으면 "수집한 자료에서 근거를 찾을 수 없어요." |
| `source` | 답의 근거가 된 원문 하나 `{ source, label, url }`. 공식 발표면 `label`은 `updates`와 같은 발표 시각이고, 언론 기사면 `source`는 언론사, `label`은 기사 제목이다. 없으면 `null` |
| `event_ids` | 전체 채팅에서 찾은 소식. 많아도 3개 **[제안]**. 없으면 `[]` |

- `event_id`가 있으면 그 소식의 글에서만(기업 질문은 위 공시 근거를 추가), 없으면 저장된 전체에서 찾는다.
- 근거가 부족하면 서버가 질문을 바꿔 최대 2번 더 찾는다. 답이 없는 질문은 그만큼 늦게 끝나므로 화면은 "찾고 있어요…"를 계속 보여준다.
- `source`와 `event_ids`는 모델이 고른 번호를 서버가 DB에서 확인해 채운다. 모델이 쓴 링크는 그대로 내보내지 않는다.
- 매매 추천과 주가 예측은 하지 않는다. 이때도 200이고 안내 문장을 `answer`에 담는다.
- **이어 묻기:** `history`가 있으면 서버가 질문을 대화 없이도 뜻이 통하게 바꾼 뒤 찾는다. "그럼 2분기는?" → "2분기 미국 경제성장률은?"
  - `history`는 질문을 이해하는 데만 쓴다. 답은 항상 새로 찾은 자료로 만든다.
  - 질문을 바꾸지 못하면 받은 질문 그대로 찾는다.
  - 서버는 대화를 저장하지 않는다. 화면이 매번 보내고, 답변에 실패한 질문은 보내지 않는다.
- 오류: `question`이 비었거나 500자를 넘거나 `history`가 3개를 넘으면 422, 없는 `event_id`면 404, 모델이 실패하면 503

## Event

모든 API가 같은 모양을 쓴다.

| 이름 | 형식 | 설명 |
|---|---|---|
| `id` | 문자열 | 소식 번호 |
| `status` | `신규` \| `후속` | 후속이면 "이어진 소식"으로 표시 |
| `title_ko` | 문자열 | 제목 |
| `summary_ko` | 문자열 | 한두 문장 요약 |
| `key_label` | 문자열 | 핵심 숫자의 이름. 예: `11월 물가 상승률` |
| `key_value` | 문자열 | 크게 보이는 값. 예: `3.8%`. 숫자가 없으면 `유지`처럼 짧은 말. 물가는 1년 전 대비, 성장률은 연율, 금리는 목표 범위 |
| `published_at` | 시각 | 마지막으로 새 내용이 나온 시각. 중복 기사와 본문이 짧은 후속으로는 바뀌지 않음 |
| `importance` | 정수 1~5 | 중요도 |
| `reliability` | 0~1 | 신뢰도 |
| `buzz` | 0~1 | 화제성 |
| `place` | `new` \| `past` \| `hidden` | 새 소식, 지난 소식, 저장만 함. 요청 때 계산 |
| `major` | 참/거짓 | 주요 표시. 요청 때 계산 |
| `compare_title` | 문자열 | 비교 표의 제목. 예: `10월과 비교하면` |
| `compare` | 목록 | `{ label, value }` |
| `why_ko` | 문자열 | 왜 중요한지 |
| `good_ko` | 문자열 | 좋은 점 |
| `worry_ko` | 문자열 | 걱정되는 점 |
| `updates` | 목록 | 공식 발표 원문 `{ source, label, url }`, 최근 순. `label`은 `12월 23일 22:30 발표`나 `12월 23일 22:30 · 3차 발표`처럼 한국 시각으로 쓴다. 기사만 있는 소식은 `[]` |
| `related` | 목록 | 관련 뉴스 `{ publisher, title_ko, url }`, 큰 언론사 먼저 3개까지 **[제안]** |
| `example_question` | 문자열 또는 `null` | 상세 화면의 예시 질문 |

```json
{
  "id": "pce",
  "status": "신규",
  "title_ko": "미국 물가가 1년 전보다 3.8% 올랐어요",
  "summary_ko": "10월 3.9%보다 조금 낮아졌어요. 한 달 전보다는 0.1% 올랐어요.",
  "key_label": "11월 물가 상승률",
  "key_value": "3.8%",
  "published_at": "2026-12-23T22:30:00+09:00",
  "importance": 5,
  "reliability": 1,
  "buzz": 0.8,
  "place": "new",
  "major": true,
  "compare_title": "10월과 비교하면",
  "compare": [{ "label": "1년 전 대비", "value": "3.9% → 3.8%" }],
  "why_ko": "연준이 금리를 정할 때 중요하게 보는 숫자예요. 목표인 2%보다 아직 높아요.",
  "good_ko": "전체 물가 상승률이 10월보다 낮아졌어요.",
  "worry_ko": "식품과 에너지를 뺀 물가는 오히려 더 올랐어요. 높은 금리가 오래갈 수 있어요.",
  "updates": [{
    "source": "미국 경제분석국(BEA)",
    "label": "12월 23일 22:30 발표",
    "url": "https://www.bea.gov/news/2026/personal-income-and-outlays-november-2026"
  }],
  "related": [{
    "publisher": "CNBC",
    "title_ko": "근원 물가 상승률, 3년 만에 가장 높아",
    "url": "https://www.cnbc.com/2026/12/23/pce-inflation-november.html"
  }],
  "example_question": "10월보다 나아진 거야?"
}
```

## 화면과 연결

| 화면 | 함수 (`frontend/src/api/index.js`) | API |
|---|---|---|
| 브리핑, 주요 소식, 왼쪽 목록 | `getEvents` | `GET /events` |
| 새 소식 알림 | `getNewEvents` | `GET /events/new` |
| 목록에 없는 소식 열기 | `getEvent` | `GET /events/{id}` |
| 전체 채팅, 소식에 대해 묻기 | `askQuestion` | `POST /ask` |
