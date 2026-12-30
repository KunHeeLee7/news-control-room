# ERD

[데이터 설계 PDF 3쪽](diagrams/NewsControlRoom_DB_Atlas.pdf) · [기업 기능 요구사항](prd-관심기업브리핑.md) · [API 명세](API명세서.md)

## 저장 위치와 수명

| 경로 또는 저장소 | 담는 값 | 확인할 점 |
|---|---|---|
| `backend/data/news.sqlite3` | v4 업무·관리 테이블 총 11개. 출처, 원문, 사건과 버전, 호출 장부, 기업과 판정 | 정식 DB. 로컬 설치마다 별도 생성한다. 서버에서는 API와 작업자가 공유한다. |
| `news.sqlite3.filings/`, `annual/sec/` | 문단 JSON, 문서 추적 기록과 SEC 수집 자료 | 메타데이터만 남으면 원문 검증을 할 수 없다. |
| `news.knowledge.chroma` | `company_knowledge`의 연차공시 문단·벡터·검색 메타데이터 | 공시 갱신·복구에 사용한다. |
| `news.chroma` | `chroma_chunks`의 긴 공식 원문 조각 | 질문할 때 필요한 원문만 색인한다. 카드 제목과 요약의 비교 벡터는 별도 프로세스 메모리에 둔다. |
| `news.chat.sqlite3` | [secret·answers](../backend/app/chat_memory.py)의 검증 키, 앞 문답과 카드 대조값 | 최근 20,000개까지 유지한다. 이 파일을 쓸 수 없으면 메모리에 1,024개까지 유지한다. 대화 본문은 브라우저에 있다. |
| `rss-web/headlines.sqlite3`, `rss-local/headlines.sqlite3` | [polls·items·aliases·translations](../backend/app/rss_store.py). 요청 간격과 허용된 제목·주소 등 | 운영과 로컬은 별도로 저장한다. 보험 전문지 두 곳의 기사 목록은 최신 피드만 메모리에 둔다. 번역용 표가 있어도 웹 경로는 번역하지 않는다. |
| 브라우저 | 관심 기업, 읽음, 테마, 방마다 최근 문답 40개 | 서버 계정별 동기화는 없다. 요청에 담는 이전 문답은 최대 6개다. |

경로는 기본 서비스의 `backend/data` 기준이다. Windows의 비영문 경로에서는 색인 위치가 달라질 수 있다. 별도 DB·Chroma·브라우저 데이터는 11개 표에 포함하지 않는다. [전체 백업 범위](../backend/README.md#65-c-서비스-백업과-복원)도 저장 위치마다 다르다.

## 관심 기업을 위한 추가 관계 [SQLite v3·v4]

[1.2 추가 SQL](../backend/migrations/002_companies.sql)로 아래 네 테이블과 연결 제약을 구현했다. 공시 색인은 [실제 10개사 Qwen3 벡터로도 검증했다](검증결과.md#63-최신-유효-공시와-색인). 6.3의 문서 ID는 소문자 티커와 SEC 제출번호를 조합한다. CIK와 원본 SHA-256은 별도 수집 목록에, 추출 문단 파일의 해시는 company_documents에 보관한다. 6.3-A에서 신규 결산기는 별도 문서로, 정정은 같은 문서의 새 판으로 등록한다. 제출번호와 원본의 관계·진행 위치·검토 보류는 DB 옆 `<DB파일>.filings/tracking/`에서 관리하며 [시점별 판 선택](../backend/app/company_knowledge.py)에 사용한다. 6.4는 Chroma 색인 폴더의 `verified/`에 판별 벡터 검증값을 저장한다. [복구 시 주의사항](../backend/README.md#64-공시-색인-점검과-복구)을 참고한다. 맞춤 표시 가능 여부는 서버 내부에서 확인한다. 화면은 `GET /companies`와 `GET /briefings`로 이 결과를 읽는다. 별도 계정 없이 고른 기업 코드는 브라우저에만 저장한다.

```mermaid
erDiagram
    companies ||--o{ company_documents : "공시"
    companies ||--o{ event_companies : "관계 판정"
    event_versions ||--o{ event_companies : "사건 버전"
    event_companies ||--o{ match_evidence : "두 출처 검증"
    articles ||--o{ match_evidence : "사건 근거"
    company_documents ||--o{ match_evidence : "공시 근거"

    companies {
        text company_id PK
        text ticker UK
        text name_ko
        text name_en
        text aliases_json
    }
    company_documents {
        text doc_id PK
        int document_version PK
        text company_id FK
        text url
        text published_at
        text content_hash
    }
    event_companies {
        int match_id PK
        text event_id FK
        int revision FK
        text company_id FK
        text state
        text relation
        text reason_ko
        text unknown_ko
        text judged_at
        int evidence_count
    }
    match_evidence {
        int match_id PK,FK
        text event_id FK
        text company_id FK
        int article_id PK,FK
        text doc_id PK,FK
        int document_version PK,FK
        text section
        text part_id PK
        int evidence_rank
    }
```

| 데이터 | 키와 보관할 값 |
|---|---|
| `companies` | 기업 ID, 티커, 한글·영문명, 별칭. 기업명만 언급한 글은 당사자인지 다시 확인한다. |
| `company_documents` | 문서 ID(그림의 `doc_id`, API의 `document_id`), 기업 ID, 원문 주소, 공개 시각, 공시 버전과 내용 식별값. 과거 판단을 재현할 수 있게 허용된 문단 또는 재구성 가능한 원본 위치를 보존한다. |
| `event_companies` | `evidence_count`는 저장 당시의 근거 쌍 수다. 판정 ID(`match_id`)가 기본 키다. 사건 ID·카드 버전·기업 ID 조합은 유일해야 한다. 직접·간접·무관과 처리 상태(대기·완료·보류·실패)를 구분한다. [6.4-A](../backend/README.md#64-a-공시-준비-후-기업-판정-재개)에서는 공시 준비 대기 중인 같은 pending 행을 갱신하며, 대기 사유는 원문과 색인으로 다시 확인한다. 인용한 공시가 새 10-K나 정정본으로 바뀐 done 행도 새 공시가 준비되면 같은 행에서 다시 판정한다. 연결 이유와 미확인 조건, 판정 시각을 둔다. |
| `match_evidence` | 판정 ID(`match_id`)에 사건 기사 ID, 문서 ID, 항목과 문단 ID를 짝으로 연결한다. 여러 쌍의 우선순위를 `evidence_rank`에 1부터 저장한다. 한 판정에서 같은 순위를 반복할 수 없다. |
| Chroma의 [`company_knowledge`](../backend/app/filing_index.py) | 문단 내용과 임베딩, 기업·문서·버전·문단 ID, 공개 시각과 항목. SQLite의 논리적 참조이며 SQL 외래 키가 아니다. |

**DB가 확인하는 범위** — `company_id`와 티커는 각각 고유하다. 공시는 `doc_id + document_version`으로 구분한다. 판정은 실제 사건 버전을 참조하며 `done`인 경우에만 `direct`, `indirect`, `unrelated` 중 하나가 필요하다. 대기·보류·실패는 관련성을 비워 둔다. 근거는 판정의 사건과 기업, 기사의 사건, 공시 버전의 기업을 복합 외래 키로 맞춘다. 같은 판정에서 같은 기사·공시 버전·문단 쌍은 한 번만 저장한다.

**[서버 검증과 저장](../backend/app/match_store.py) (3.2)** — 현재 카드 버전을 만든 기사와 해당 기업이 사건 시점까지 공개한 문서별 최신 공시를 연결한다. 공시 파일의 해시와 문단을 확인한 뒤 판정과 근거 쌍을 한 트랜잭션에 넣는다. 조회할 때 문단 ID와 항목을 다시 대조한다. 기업 판정 API는 모든 근거가 확인된 직접·간접 판정만 돌려준다. 화면에서 8-K의 기업 번호로 따로 붙이는 ‘회사 발표’는 이 판정 없이도 보일 수 있다. 누락, 상충, 검색 실패는 무관 판정과 다르다.

**공시 검색과 복구 (2.4)** — 회사·문서·버전·문단 ID로 저장한다. 정정 시 이전 버전에서 본문이 같은 문단은 벡터를 재사용한다. 사건 당시 공개된 각 문서의 최신 버전으로만 검색하고 결과를 SQLite 및 보관한 문단과 대조한다. 색인이 불완전하면 해당 버전을 다시 등록한다. [실행 방법](../backend/README.md#공시-전용-검색)

**[판정 재사용과 변경 처리](../backend/app/match_jobs.py) (3.3)** — 같은 사건·버전·기업은 사용자 수와 무관하게 한 판정을 공유한다. `events.revision`과 맞는 결과만 읽고 후속 발표 전의 판정은 이력으로 남긴다. 사건 전에 새 연차보고서나 정정본이 공개됐으면 이전 공시를 인용한 현재 판정만 재검토한다. 재검토 전까지 화면과 질문에서는 빼고, 근거는 백업 검증을 위해 남긴다. 재검토 시 `match_id`를 유지하고 판정과 근거 쌍을 함께 교체한다. 공시 원본은 버전별로 유지하되 같은 카드 키의 이전 판정 사본은 따로 보존하지 않는다.

### 기존 DB를 v4로 전환할 때

새 DB는 v4로 생성한다. 기존 v1~v3는 `Database`로 열기만 하면 그대로 유지한다. [통합 실행기](../backend/app/launch.py)와 배포 서버는 시작할 때 사본을 만든 뒤 v4로 자동 전환한다. 직접 전환할 때는 [백업과 복원 절차](../backend/README.md)를 거친 복원본에서 `Database.upgrade()`를 실행한다. v1은 4개 테이블을 추가해 v2를 거친다. [v3 변경](../backend/migrations/003_evidence_order.sql)은 테이블 수를 11개로 유지하고 근거 개수·순위와 중복 순위 방지 인덱스를 추가한다. 옛 단일 근거는 1순위로 옮긴다. 옛 복수 근거는 재판정 전까지 순위가 비어 있어 공개하지 않는다. 오류가 발생하면 추가한 테이블과 버전 변경을 함께 취소한다. [검증 기록](개발기록.md#작업-12-검증)

[v4 변경](../backend/migrations/004_excluded.sql)은 기사 처리 상태에 `excluded`를 추가한다. 해설처럼 정상 제외된 기사는 원문 식별자를 남기고 사건 ID·관계·잠금·재시도 시각·오류는 비운다. 판정 실패와 구분하며 재선점하지 않는다. 버전 4에서도 테이블은 총 11개다. [기사 처리 기록](개발기록.md#작업-54-b-기사-처리와-기업-재판정)

## 공통 구조 (v1부터 v4까지)

아래의 카드 벡터 저장 방식은 초기 구현 기록이며 서비스에서 쓰지 않는다. 기사 벡터는 [질문 검색](../backend/app/passages.py)이 쓴다. 긴 공식 원문에 처음 질문할 때 문단을 `article`로 저장한다. 둘 다 관심 기업 설계에서 사용하는 공시 색인과 분리한다. 대화는 표에 넣지 않는다. 서버는 자기가 준 답인지 확인할 식별값만 DB 옆 `<DB 이름>.chat.sqlite3`에 최근 2만 개까지 두며, 질문과 답의 내용은 저장하지 않는다.

아래는 v4의 공통 테이블과 검색 컬렉션이다. 기사와 카드의 `index_state`를 신규 공시의 처리 상태로 해석하면 안 된다.

- [DB 실행과 연동](../backend/README.md) · [SQLite 초기 스키마](../backend/migrations/001_init.sql) · v1의 7개 표에 기업 관련 표 4개가 추가됐다. Chroma 연결선은 애플리케이션이 대조하는 논리 관계다.
- 관련 문서: [기획서](prd-관심기업브리핑.md), [API 명세서](API명세서.md), [로직 흐름도](로직흐름도.md)

```mermaid
erDiagram
    sources ||--o{ articles : "수집한다"
    events |o--o{ articles : "묶는다"
    events ||--o{ event_updates : "공식 발표"
    articles ||--o| event_updates : "근거가 된다"
    articles |o--o{ chroma_chunks : "나눈다"
    events |o--o{ chroma_chunks : "원문이 속한 사건"

    events ||--|{ event_versions : "발행 이력"
    articles ||--o| event_versions : "변경 원인"
    articles |o--o{ model_calls : "요청 기록"

    service_state {
        int id PK
        text mode
        text watermark
    }
    event_versions {
        text event_id PK,FK
        int revision PK
        int article_id FK
        text action
        text snapshot_json
        text changed_at
        text model
        text prompt_version
    }
    model_calls {
        int id PK
        text request_id UK
        text quota_scope
        int article_id FK
        text model
        text task
        text started_at
        int elapsed_ms
        text outcome
        text error_code
    }
    sources {
        int id PK
        text name "예: 연준, 노동부, 백악관"
        text kind "official 또는 news"
        text feed_url
        int interval_min "공식 15 또는 60분"
        int enabled
        text cursor_value
        text last_success_at
        text last_error
    }
    events {
        text id PK
        text status "신규 또는 후속"
        text country
        text institution
        text indicator
        text period_key
        text release_stage
        text verification
        text verification_reason
        int revision
        text index_state
        text title_ko
        text summary_ko
        text key_label
        text key_value
        text compare_title
        text compare_json
        text why_ko
        text good_ko
        text worry_ko
        text example_question
        int importance "1-5"
        text importance_reason
        real reliability
        real buzz
        text published_at "새 내용이 나온 시각"
        text changed_at "화면에 올라온 시각"
        text created_at
    }
    articles {
        int id PK
        int source_id FK
        text event_id FK "처리 전에는 비어 있음"
        text url UK
        text publisher
        text title
        text title_ko
        text published_at
        text collected_at
        text relation "신규, 중복, 후속"
        text state "pending, processing, done, failed, excluded(v4)"
        text source_kind FK
        text body_text
        text content_hash
        text origin_key
        text title_key
        int priority
        text index_state
        text lease_until
        text next_try_at
        text last_error
        int tries
    }
    event_updates {
        int id PK
        text event_id FK
        int article_id FK "공식 발표 글"
        text source_kind FK
        text change_ko "예: 3차 발표"
        text published_at
    }
    chroma_chunks {
        text id PK
        text kind "article 또는 card"
        int article_id
        text event_id
        int revision
        text doc_key
        int part
        int published_ts
        text document
        vector embedding
    }
```

`chroma_chunks`는 SQLite의 표가 아니라 기사 검색용 Chroma 컬렉션이다. SQLite와 외래 키로 묶이지 않으므로 `event_id`와 `article_id`를 메타데이터로 넣어 서버가 맞춘다. Windows에서 경로에 한글이 있으면 영어 경로에 따로 저장한다.

## 표마다 하는 일

| 표 | 하는 일 |
|---|---|
| `sources` | 출처와 마지막 수집 결과. "연준 자료를 불러오지 못했어요" 안내에 쓴다. |
| `events` | 화면의 소식 하나. 점수도 여기에 둔다. |
| `articles` | 수집한 글 하나. 신뢰도와 화제성은 여기서 기사 수를 세어 구한다. |
| `event_updates` | 소식에 붙은 공식 발표. 상세 화면의 "공식 발표 원문"이 된다. 기사는 넣지 않는다. |
| `event_versions` | 새 카드, 공식 재작성, 후속 발표 시점의 카드 원본을 보존한다. |
| `model_calls` | 재시도까지 포함한 모델별 호출량과 시간, 오류 코드. |
| `service_state` | 실사용·시연 구분과 변경 조회의 순서를 보장하는 단일 행. |
| `chroma_chunks` | 현재 서비스는 긴 원문의 `article` 조각만 검색한다. `card`는 초기 요약 색인 실험에서 쓴 값이다. |

## 정한 이유

- **`articles.url`은 겹치지 않게 한다.** 같은 출처를 다시 조회해도 한 번만 저장된다.
- **`published_at`과 `changed_at`을 나눈다.** 새 소식과 지난 소식은 발표 시각(`published_at`)으로, 새 알림은 `changed_at`과 `published_at` 중 늦은 시각으로 정한다. `changed_at`은 카드를 새로 썼을 때만 바꾼다. 신규 카드, 후속 내용 추가, 기사로 만든 카드를 공식 발표로 다시 쓴 경우다.
- **`place`와 `major`는 저장하지 않는다.** 시간이 지나거나 기사가 늘면 바뀌므로 요청 때 계산한다.
- 비교 표가 있으면 `events.compare_json`에 저장한다. 현재 자동 생성 카드는 비교 표를 만들지 않는다.
- **언론 피드에 있는 날짜를 공식 카드에 붙이지 않는다.** 현재 GDELT는 정기 수집 대상에서 빠져 있다. 세 매체의 원제와 시각은 [별도 경로](../backend/app/rss_edition.py)가 검증한다.
- **공식 원문은 출처별로 본문 또는 제공된 요약을 사용한다.** 세 매체의 보도는 원제와 매체명·링크를 함께 표시한다. 이 목록의 기사를 `articles`에 복사하지 않는다.
- **`relation`의 후속 처리는 공식 발표로 한정한다.** 일반 기사 입력 경로와 웹 언론 목록은 별개다.
- **회원 표는 없다.** 대화 원문은 브라우저에, 검증용 값은 별도 파일에 보관한다.
- **시각은 UTC로 저장한다.** 일반 뉴스 API 시각은 한국 시각으로 변환한다.
- 보관된 사건이라도 질문 범위와 선택 한도에 따라 답변 후보에 들지 않을 수 있다.


## 응답으로 바꾸는 법

| API의 값 | 가져오는 곳 |
|---|---|
| `updates[]` | `event_updates` → `articles.url`, `sources.name`. `label`은 발표 시각과 `change_ko`로 만든다. 예: `12월 23일 22:30 · 3차 발표` |
| `related[]` | `articles` 중 출처가 `news`인 것. 언론사마다 하나씩, 등록 우선순위와 최신순으로 최대 3개 |
| `compare[]` | `events.compare_json` |
| `sources[].ok` | `last_error`가 비어 있으면 참. 아직 수집 전이어도 참이다. |

## 인덱스

`articles`는 `source_id`와 `source_kind`를 한 쌍으로 출처에 연결한다. `event_updates`는 `article_id`와 `event_id`, `source_kind`로 원문을 참조한다. 두 표의 `source_kind`는 복합 외래 키의 일부다.

[001_init.sql](../backend/migrations/001_init.sql)의 발표 시각, 변경 시각, 지표·기간, 처리 대기열, 사건별 기사·발표와 호출량 조회 인덱스를 사용한다.
