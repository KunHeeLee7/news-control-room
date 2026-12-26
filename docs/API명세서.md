# API 명세서

## 1.4~1.5 구현 범위

[임시 서버 실행법](../backend/README.md) · [응답 모델](../backend/app/schemas.py) · [API 시험](../backend/tests/test_api.py)

| 요청 | 성공 | 오류 |
|---|---|---|
| `GET /health` | 200. 빈 DB여도 일반 뉴스 테이블과 서비스 상태를 읽을 수 있으면 정상 | SQLite 조회 불가 시 503 |
| `GET /events` | 200. 새 소식·지난 소식·주요 소식·출처 상태와 기준 시각 | DB 조회 실패 시 503 |
| `GET /events/new?since=…` | 200. 기준 시각 이후 변경된 최신 카드와 새 기준 시각 | 누락·잘못된 기준 시각 422, DB 조회 실패 503 |
| `GET /events/{id}` | 200. 아래 `Event` 한 건. 목록에서 숨긴 소식도 ID로 접근 가능 | 없는 사건은 404, SQLite 조회 불가 시 503 |

데모의 상태 응답은 `{"status":"ok","mode":"demo","filing_search":"not_configured"}`다.

`mode`는 임시 예시 `demo` 또는 실사용 `live`다. `filing_search`는 미연결 `not_configured`, 준비됨 `ready`, 장애 `unavailable`을 구분한다. 현재 기본 실행은 미연결이다. 장애는 고정 상태 함수로 시험했다. 공시 상태와 무관하게 일반 카드가 열려야 한다.

없는 사건은 `{"detail":"해당 소식을 찾을 수 없어요."}`를 반환한다. 처리 중 예상하지 못한 오류는 500과 일반 안내 문구를 돌려준다. 예외 원문, 키, DB 경로는 응답에 넣지 않는다. 요청한 ID와 원문은 응답 모델이 허용한 필드에만 출력한다.

기업 조회와 질문 연결은 4단계 예정이다. 일반 뉴스 필드나 팀의 기존 질문 규격은 바꾸지 않았다.

## 관심 기업용 추가 규격 [제안]

아래 기업 기능은 구현 전이다. [화면](prd-관심기업브리핑.md#6-화면과-시연) · [기업별 판정과 근거](ERD.md)

| 요청 | 결과 |
|---|---|
| `GET /companies` | 선택 가능한 기업의 `ticker`, `name_ko` 목록. 지원 목록 자체와 공시 확보 상태를 구분한다. |
| `GET /briefings?tickers=NVDA,AAPL` | `checked_at`, `items`, `analysis_status` 반환. 기업별 분석 결과를 재사용하며 전달된 티커만 필터링한다. |
| `POST /ask`에 선택 항목 `ticker` 추가 | 기업 연결 질문은 `event_id`와 `ticker`를 함께 받고 `evidence`를 추가한다. 일반 질문은 기존 `source`, `event_ids` 유지. |

**목록** — 로그인 없이 브라우저가 선택을 저장한다. 빈 선택은 `items: []`, 지원하지 않는 티커는 422, 반복 티커는 한 번만 처리한다. 사건마다 최신 카드 한 장에 선택 기업별 `matches`를 묶는다. 일반 목록의 중요도 필터와 별개로 검증된 낮은 점수 사건도 포함할 수 있다. 정렬은 최근 변경순을 제안한다.

## 0.2 공통 입출력 합의안

**12/28 월요일 팀 검토용 [제안]** · [시연 원문](prd-관심기업브리핑.md#시연-원문) · [저장 관계](ERD.md) · [검증 기록](개발기록.md#작업-02-검증)

아래는 “미국 반도체 수출 규제 소식이 왜 엔비디아 목록에 뜨지?”를 한 건으로 따라가는 예시다. **고정 응답과 임시 SQLite로 C의 검증·저장·내부 재조회를 확인했다. 실제 모델 판정과 D의 HTTP 조회는 아직 연결하지 않았다.** 날짜와 링크는 시연 자료를 따랐다. 식별자, 시·분·초, 점수, 문단 요약과 응답은 테스트용이다. 실제 처리는 원문에서 확인한 시각을 쓰며 확인할 수 없는 시점은 판단을 보류한다.

| 넘기는 쪽 | 받는 쪽 | 전달할 값 |
|---|---|---|
| 뉴스 수집·분석 | SQLite | A의 기사와 카드 초안. 저장 후 사건 번호와 버전을 돌려받는다. |
| 공시 검색 | 기업 분석 | B의 후보 문단과 출처 식별자. 비슷하다는 이유만으로 노출하지 않는다. |
| 기업 분석 | 저장·검증 | C의 판단과 근거 번호. 서버가 실제 기사의 소속과 공시 버전을 재확인한다. |
| 서버 | 화면 | D의 맞춤 카드와 E의 질문 응답. 출처 주소는 서버가 보관한 값만 쓴다. |

### A. 기사 한 건을 사건 카드로 만들기

내부 전달 예시다. `article`은 수집·저장된 글, `decision`은 [apply_result](../backend/app/db.py)에 넘길 판정, `saved`는 저장 후 확인할 키다. 기존 함수에 JSON 전체를 한 번에 전달하지 않는다. 기사 번호와 작업 시도 횟수는 서버가 `claim_next()`에서 얻는다.

```json
{
  "article": {
    "article_id": 1,
    "publisher": "BIS",
    "title": "미국, 첨단 반도체 수출 통제 기준 변경",
    "published_at": "2023-10-17T14:00:00Z",
    "section": "pp. 1–2",
    "url": "https://www.bis.gov/media/documents/2023.10.17-bis-press-release-acs-sme-rules-final-js.pdf"
  },
  "decision": {
    "action": "create",
    "relation": "신규",
    "target_event_id": null,
    "evidence_article_ids": [1],
    "card": {
      "title_ko": "미국, 첨단 반도체 수출 통제 기준 변경",
      "summary_ko": "미국이 중국 등으로 수출하는 첨단 반도체의 통제 기준을 변경한다고 발표했다.",
      "key_label": "발표 기관",
      "key_value": "미국 상무부 BIS",
      "why_ko": "수출 허가가 필요한 범위가 달라질 수 있다.",
      "good_ko": "공개된 기준을 바탕으로 적용 조건을 확인할 수 있다.",
      "worry_ko": "개별 제품에 미치는 영향은 추가 확인이 필요하다.",
      "importance": 3,
      "importance_reason": "반도체 업종의 수출 조건과 관련된다."
    }
  },
  "saved": {"event_id": "export-rule-20231017", "revision": 1}
}
```

- `article_id`는 양의 정수, `event_id`는 문자열, `revision`은 1부터 증가하는 정수다. 일반 카드의 `id`가 바로 `event_id`다. 일반 화면용 응답은 버전을 생략하므로 분석할 때는 SQLite의 최신 버전을 읽는다.
- `decision.relation`은 신규·중복·후속이다. `create`는 대상이 없고, `attach`는 기존 사건에 출처만 붙인다. `update`는 공식 후속, `promote`는 첫 공식 근거로 다시 쓰는 경우다. 새로 발행할 때만 버전을 올린다. 아래 C의 기업 관련성 값과 섞지 않는다.
- 기존 SQLite에는 발표문의 페이지 위치 전용 칸이 없다. `section`의 보관 위치는 월요일에 정한다. 실제 웹 응답에는 확인된 위치만 표시한다.

### B. 검색한 공시 문단

`company_knowledge`에서 검색한 후보 한 건의 전달 형식이다. 긴 벡터는 전달하지 않는다. `text`는 이해를 위한 요약 예시이며 실제 검증에서는 허용된 원문 문단을 대조한다.

```json
{
  "company_id": "nvda",
  "ticker": "NVDA",
  "document_id": "nvda-fy23",
  "document_version": 1,
  "part_id": "risk-151",
  "published_at": "2023-02-24T22:23:43.000000Z",
  "section": "Item 1A",
  "text": "엔비디아는 A100과 H100의 중국 수출에 적용되는 기존 허가 요건을 설명했다.",
  "url": "https://www.sec.gov/Archives/edgar/data/1045810/000104581023000017/nvda-20230129.htm"
}
```

[실제 문단 준비](../backend/README.md#엔비디아-공시-문단-준비)에서 확인한 수출 허가 근거는 `risk-151`이다. 이 사례의 `published_at`은 SEC 접수 시각을 UTC로 변환한 대체값이다. 별도 배포 시각은 확인하지 못했다.

`ticker`는 화면에서 보내는 종목 코드다. 서버가 기업 목록에서 내부 `company_id`로 바꾼다. 공시 번호는 ERD의 `doc_id`에 대응한다. 문단은 `document_id + document_version + part_id`로 찾는다. 사건 시각 이하의 공시만 허용하며 정정본으로 과거 버전을 덮어쓰지 않는다.

### C. 기업 분석 결과와 두 근거

판정 입력은 A의 저장 키·사건 시각·제목·요약·기사 ID와 B의 기업·문단 후보다. 아래는 서버가 판정 대상과 검증한 결과를 합친 내부 레코드 예시다. 모델은 관련성·이유·미확인 조건·후보 번호만 제시하고 서버가 ID와 소속을 검증한다.

```json
{
  "event_id": "export-rule-20231017",
  "revision": 1,
  "company_id": "nvda",
  "state": "done",
  "relation": "indirect",
  "reason_ko": "미국 발표와 엔비디아 공시는 모두 첨단 반도체의 중국 수출 허가 요건과 관련된다.",
  "unknown_ko": "새 기준이 개별 제품에 적용되는지와 매출 영향은 추가 확인이 필요하다.",
  "evidence_pairs": [
    {"article_id": 1, "document_id": "nvda-fy23", "document_version": 1, "part_id": "risk-151"}
  ]
}
```

1. `event_id + revision + company_id`로 판단 한 건을 찾는다. 저장 시 서버가 발급한 `match_id`로 근거 쌍을 연결한다. 오래된 카드 판정은 최신 화면에서 제외한다.
2. `article_id`가 그 사건에 속하고 해당 버전에 쓰인 자료인지 확인한다. [기존 원문 조회](../backend/app/db.py)의 `resolve_evidence`는 기사와 사건을 대조한다. [판정 저장 모듈](../backend/app/match_store.py)은 카드 버전을 만든 기사 ID와 발표 시각을 추가로 대조한다.
3. 공시의 기업, 공개 시각, 문서 버전과 문단을 확인한다. 하나라도 어긋나면 맞춤 카드와 답변 근거에서 제외한다. URL은 A와 B의 원문 기록에서 복원한다.
4. `done`에는 `direct`(당사자), `indirect`(공시로 연결), `unrelated`(무관) 중 하나만 쓴다. 앞의 두 값은 검증된 근거 쌍이 최소 하나 필요하다. `pending`(처리 중), `held`(자료 부족), `failed`(조회 실패)는 `relation: null`과 빈 근거 목록을 쓴다. 무관과 판단 보류를 구분한다.

**3.1 모델 응답 규칙** · 아래 표는 서버가 조립한 C와 구별되는 내부 입력 형식이다. 고정 응답으로 검증했다. `generate`는 다음 네 필드만 담은 JSON 객체 한 개를 문자열로 반환한다.

| 필드 | 허용 범위 |
|---|---|
| `relation` | `direct`, `indirect`, `unrelated`, 또는 판단할 수 없을 때 JSON `null` |
| `reason_ko`, `unknown_ko` | 각각 1~500자의 한국어 일반 문장. 링크·마크업과 근거 번호는 쓰지 않는다. |
| `candidate_numbers` | 현재 후보 목록에서 1부터 시작하는 정수 배열. 직접·간접은 하나 이상, 무관·판단 보류는 빈 배열 |

[고정 응답 시연](../backend/README.md#기업-관련성-판정-시연)에서는 A의 사건 버전과 그 버전을 만든 기사 한 건을 사용한다. 모델에는 사건 시각·제목·요약·티커와 번호가 붙은 문단을 전달한다. 모델이 기사 ID·문서 ID·URL·처리 상태를 지정할 수 없다. 서버가 번호를 원래 순서의 후보와 연결한 뒤 실제 키로 C를 만든다.

| 처리 상황 | `state` | `relation`과 근거 |
|---|---|---|
| 유효한 직접·간접 판정 | `done` | `direct` 또는 `indirect`와 선택한 모든 근거 쌍 |
| 무관하다는 명시적 판정 | `done` | `unrelated`와 빈 목록 |
| 시각·기사·문단 부족, 판단 보류, 관련 판정에 인용 누락 | `held` | `null`과 빈 목록 |
| 조회·생성 장애, 형식 오류, 범위 밖·중복 번호, 임의 링크 | `failed` | `null`과 빈 목록 |

번호 하나라도 잘못되면 유효한 번호만 골라 쓰지 않는다. 보류·실패에서는 두 설명 필드도 `null`로 비운다. `pending`은 처리 시작 상태로 남겨 두고 이 함수의 최종 반환에는 쓰지 않는다. 3.1은 문장 내용의 사실성이나 실제 DB 소속을 보증하지 않는다.

**3.2 저장과 재조회** · [서버 내부 실행법](../backend/README.md#두-출처-검증과-저장)에서 C 한 건과 검증된 모든 근거 쌍을 함께 저장한다. 사건 당시 공개된 문서별 최신 버전과 원본 문단을 검사한다. 공시 항목은 해당 문단에서 가져온다. 하나라도 잘못되면 이번 저장 전체를 취소한다. 근거가 없는 무관·보류·실패는 상태만으로 구별하며 맞춤 조회에서 제외한다. 재조회 시 등록된 근거가 손상돼도 일부만 골라서 보여 주지 않는다.

**3.3 공유와 재검토** · [분석 작업](../backend/README.md#판정-공유와-정정-처리)은 C의 키로 기존 결과를 확인하고 조회 경로는 모델을 호출하지 않는다. 새 카드가 발행되면 이전 판정은 즉시 조회에서 제외한다. 정정본 공개 시각부터 다음 정정본 공개 직전까지의 사건 중 이전 판본을 인용한 판정만 다시 확인한다. 아래 D는 4.1에서 연결할 HTTP 계약이다.

### D. 맞춤 카드 조회

`GET /briefings?tickers=NVDA`의 200 응답 예시다. 먼저 저장된 판정을 확인한다. 조회할 때마다 모델을 호출하지 않는다.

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
      "reason_ko": "미국 발표와 엔비디아 공시는 모두 첨단 반도체의 중국 수출 허가 요건과 관련된다.",
      "unknown_ko": "새 기준이 개별 제품에 적용되는지와 매출 영향은 추가 확인이 필요하다.",
      "evidence": [
        {"kind":"event","article_id":1,"published_on":"2023-10-17","section":"pp. 1–2","label":"BIS 2023-10-17","url":"https://www.bis.gov/media/documents/2023.10.17-bis-press-release-acs-sme-rules-final-js.pdf"},
        {"kind":"filing","document_id":"nvda-fy23","document_version":1,"part_id":"risk-151","published_on":"2023-02-24","section":"Item 1A","label":"NVIDIA FY2023 10-K · Item 1A","url":"https://www.sec.gov/Archives/edgar/data/1045810/000104581023000017/nvda-20230129.htm"}
      ]
    }]
  }]
}
```

- 한 카드의 `matches`에 선택 기업별 결과를 모은다. **[제안]** 첫 화면은 검증된 한 쌍을 보여 주고, 더 많은 근거는 서버에 보존한다. `published_on`은 출처 기준 표시 날짜다. 시간 비교에는 `published_at`을 쓴다.
- `ready`는 확인이 끝난 상태다. `ready`이고 선택값이 있는데 `items`가 비면 확인된 관련 소식이 없다. 일부 대기·보류·실패가 있으면 `partial`로 표시하고 확인된 다른 결과는 유지한다. 요청 범위 전체가 조회 장애라면 `unavailable`로 표시한다. 두 경우 모두 빈 목록을 무관으로 해석하지 않는다.
- 맞춤 목록은 열거나 새로 고칠 때 다시 조회한다. 일반 알림과 갱신 시각은 별도다. 공시 조회에 실패해도 일반 목록은 유지한다.

### E. 같은 질문을 세 가지 상황에서 확인하기

**고정 요청** · `POST /ask`. 아래 세 경우 모두 이 본문을 그대로 쓴다. 처리 상태는 서버에서 결정한다. 요청자가 상태나 출처를 지정하지 않는다.

```json
{
  "event_id": "export-rule-20231017",
  "ticker": "NVDA",
  "question": "이 발표가 엔비디아와 어떤 관련이 있어?",
  "history": []
}
```

| 같은 대상의 조건 | 내부 상태 | 기업 목록 200 | 질문 결과 |
|---|---|---|---|
| 두 근거가 일치 | `done / indirect` | `ready` · D의 카드 1건 | 200 · `answered`와 근거 2개 |
| 조회는 성공했지만 연결할 문단 부족 | `held / null` | `partial` · 빈 목록 | 200 · `insufficient_evidence`와 근거 0개 |
| 저장된 유효한 결과도 없고 공시 조회 실패 | `failed / null` | `unavailable` · 빈 목록 | 503 · `detail`로 재시도 안내 |

**정상 응답 · 200**

```json
{
  "event_id": "export-rule-20231017",
  "revision": 1,
  "ticker": "NVDA",
  "answer_status": "answered",
  "answer": "두 자료 모두 첨단 반도체의 중국 수출 허가 요건을 다뤄요. 새 기준이 어떤 제품에 적용되는지는 더 확인해야 해요.",
  "evidence": [
    {"kind":"event","article_id":1,"published_on":"2023-10-17","section":"pp. 1–2","label":"BIS 2023-10-17","url":"https://www.bis.gov/media/documents/2023.10.17-bis-press-release-acs-sme-rules-final-js.pdf"},
    {"kind":"filing","document_id":"nvda-fy23","document_version":1,"part_id":"risk-151","published_on":"2023-02-24","section":"Item 1A","label":"NVIDIA FY2023 10-K · Item 1A","url":"https://www.sec.gov/Archives/edgar/data/1045810/000104581023000017/nvda-20230129.htm"}
  ]
}
```

**자료 부족 · 200**

```json
{
  "event_id": "export-rule-20231017",
  "revision": 1,
  "ticker": "NVDA",
  "answer_status": "insufficient_evidence",
  "answer": "이 발표와 엔비디아를 연결할 공시 근거를 확인하지 못했어요.",
  "evidence": []
}
```

**조회 장애 · 503**

```json
{"detail": "지금은 공시를 조회할 수 없어요. 잠시 후 다시 시도해 주세요."}
```

- 기업 질문의 200 응답은 `answer_status`와 `evidence`를 사용한다. 일반 질문은 아래의 `source`와 `event_ids`를 유지한다. 모델 자체가 응답하지 않아도 503을 돌려준다. 이미 검증된 카드의 개별 질문에 답할 자료만 부족한 경우에는 카드 판정을 바꾸지 않는다.
- 티커만 보내거나 미지원 티커를 보내면 422, 유효한 형식이지만 사건이 없으면 404다. 서버가 최신 버전을 읽고 응답 직전에 다시 확인한다. 화면은 선택한 사건·버전·기업이 바뀌면 이전 대화와 늦게 도착한 답변을 버린다.
- 이어 묻기는 같은 사건·버전·기업에서 최근 3회까지 전달한다. 대화 내용은 질문 해석에만 사용한다. 예를 들어 “그럼 수출이 중단됐어?”라는 질문은 두 자료로 결론을 내릴 수 없으면 보류한다.

### 월요일에 확정할 값 [제안]

| 논의할 것 | 이번 시연에 적용할 가정 |
|---|---|
| 수집·DB | 기사 항목 위치를 보관하는 방식, 공시 버전 정수와 문단 ID 조합, 사건 시각을 확인할 수 없을 때 보류 |
| 분석·서버 | `state`와 `relation`의 표기, 여러 근거 쌍 중 대표 한 쌍을 고르는 기준, `partial`과 `unavailable`의 구분 |
| 화면·서버 | 기업 질문 전용 응답과 `answer_status`, 최신 버전 응답을 화면에서 대조하는 방식, 낮은 중요도 사건의 맞춤 노출 |

## 일반 뉴스와 질문 규격

이하 예시는 일반 뉴스 화면용 고정 데이터다. 기업 질문의 응답은 위 E를 따른다.

- 서버: FastAPI, 기본 주소 `http://localhost:8000`
- 현재 서버는 상태 확인과 일반 목록·새 소식·단건 조회를 지원한다. 화면은 예시 데이터로 움직인다. (`frontend/src/api/index.js`)
- 관련 문서: [기획서](prd-관심기업브리핑.md), [ERD](ERD.md), [로직 흐름도](로직흐름도.md)

## 공통 규칙

- 주고받는 형식은 JSON(UTF-8), 이름은 `snake_case`
- 시각은 시간대를 붙인 ISO 8601. 예: `2026-12-23T22:30:00+09:00`
- 주소에 시각을 넣을 때는 `+`를 `%2B`로 바꾼다. 그대로 두면 빈칸으로 읽힌다.
- 로그인은 없다. RNGD API 키는 서버의 `.env`에만 두고 응답에 넣지 않는다.
- 오류 응답에는 `detail`을 둔다. 서비스 오류는 설명 문자열, 요청 검증 오류는 필드별 목록을 허용한다.

| 코드 | 뜻 |
|---|---|
| 200 | 성공. 찾은 것이 없어도 200이고 목록이 비어 있다. |
| 404 | 그 `id`의 소식이 없음 |
| 422 | 보낸 값의 형식이 틀림 |
| 503 | 질문에 필요한 모델 또는 공시 검색 서비스에 장애가 있음 |

## 1. 소식 목록 `GET /events`

첫 화면을 열 때와 새 소식 알림에서 "보기"를 누를 때 부른다.

```json
{
  "checked_at": "2026-12-24T07:00:00+09:00",
  "fresh": [],
  "past": [],
  "major": [],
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

`major`의 소식은 `fresh`나 `past`에도 들어 있을 수 있다. 중요도 1~2점인 소식은 일반 목록에서 제외한다. 기업별 맞춤 목록은 별도 기준을 쓴다.

## 2. 새 소식 확인 `GET /events/new?since=`

화면을 열어둔 동안 1분마다 부른다.

| 받는 값 | 필수 | 설명 |
|---|---|---|
| `since` | 예 | 마지막으로 받은 `checked_at` |

```json
{ "checked_at": "2026-12-23T22:31:00+09:00", "events": [] }
```

- `events`: `since` 뒤에 화면에 올라온 새 소식(중요도 3점 이상, 발표 후 24시간 미만). 없으면 `[]`
- 발표 시각이 아니라 **화면에 올라온 시각**(`events.changed_at`)으로 찾는다. 발표 시각으로 찾으면, 수집과 요약에 1분 넘게 걸린 소식이 알림에서 빠진다.

### 기준 시각과 재시도

- 조회 범위는 `since < changed_at ≤ checked_at`이다. 새 소식과 지난 소식은 이번 응답의 `checked_at`에서 발표 시각을 뺀 값으로 나눈다. 정확히 24시간이면 지난 소식이며 새 알림에서 제외한다.
- `since`는 한 번만 보낸다. `YYYY-MM-DDTHH:MM:SS`에 선택적으로 소수 초 1~6자리, 끝에 `Z` 또는 `±HH:MM`이 필요하다. 시간대를 생략하거나 존재하지 않는 날짜, 미래, 빈 값, 중복 값을 보내면 422다. URL에서 `+`를 그대로 보내 공백이 되어도 422다.
- 여러 사용자가 같은 시각으로 요청해도 각자 결과를 받는다. 같은 사건이 그 사이 여러 번 갱신되면 최신 카드 한 장만 반환한다. 단순 중복 기사 추가는 알림을 만들지 않는다. 응답은 변경 시각 내림차순, 동률은 사건 ID 오름차순이다.
- 성공 후에는 빈 결과여도 새 `checked_at`을 사용한다. 재시도 시 이전 기준을 다시 사용하면 같은 카드가 올 수 있으므로 화면은 ID로 중복을 제거한다. 두 조회 응답은 `Cache-Control: no-store`를 사용한다. [검증한 JS 호출 예시](../backend/README.md#목록과-새-소식-확인)

## 3. 소식 하나 `GET /events/{id}`

목록에서 빠진 소식을 주소로 바로 열거나 채팅에서 찾았을 때 부른다. `Event` 하나를 돌려준다. 저장만 한 소식도 돌려주고, 없으면 404다.

> FastAPI에서는 `/events/new`를 `/events/{id}`보다 먼저 등록해야 한다. 순서가 바뀌면 `new`를 `id`로 읽는다.

## 4. 질문 `POST /ask`

아래 요청과 응답은 티커를 생략한 일반 질문 예시다.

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
| `ticker` | 기업 질문만 | 지원하는 종목 코드. 이 경우 `event_id`도 필수이며 응답은 E를 따른다. |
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

일반 뉴스 목록과 단건 조회에서 사용하는 형식이다. 맞춤 카드 형식은 D를 따른다.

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
| 관심 기업 선택·목록 | `getCompanies`, `getBriefings` [제안] | `GET /companies`, `GET /briefings` |
| 기업별 질문 | `askQuestion` 확장 [제안] | `POST /ask`에 기업·사건 전달 |
