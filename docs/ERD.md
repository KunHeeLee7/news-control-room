# ERD

- 상태: 설계. 소식과 글은 SQLite에, 검색용 글 조각과 벡터는 Chroma에 둔다. **[제안]**
- 관련 문서: [기획서](prd-경제뉴스관제실.md), [API 명세서](API명세서.md), [로직 흐름도](로직흐름도.md)

```mermaid
erDiagram
    sources ||--o{ articles : "수집한다"
    events |o--o{ articles : "묶는다"
    events ||--o{ event_updates : "공식 발표"
    articles ||--o| event_updates : "근거가 된다"
    articles |o--o{ chroma_chunks : "나눈다"
    events |o--o{ chroma_chunks : "요약도 넣는다"

    sources {
        int id PK
        text name "예: 미국 연준, GDELT, PBS"
        text kind "official 또는 news"
        text feed_url
        int interval_min "1 또는 15"
        text last_success_at
        text last_error
    }
    events {
        text id PK
        text status "신규 또는 후속"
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
        text state "pending, done, failed"
        int tries
    }
    event_updates {
        int id PK
        text event_id FK
        int article_id FK "공식 발표 글"
        text change_ko "예: 3차 발표"
        text published_at
    }
    chroma_chunks {
        text id PK
        text kind "article 또는 card"
        int article_id
        text event_id
        int published_ts
        text document
        vector embedding
    }
```

`chroma_chunks`는 SQLite의 표가 아니라 Chroma 컬렉션이다. SQLite와 외래 키로 묶이지 않으므로 `event_id`와 `article_id`를 메타데이터로 넣어 서버가 맞춘다.

## 표마다 하는 일

| 표 | 하는 일 |
|---|---|
| `sources` | 출처와 마지막 수집 결과. "연준 자료를 불러오지 못했어요" 안내에 쓴다. |
| `events` | 화면의 소식 하나. 점수도 여기에 둔다. |
| `articles` | 수집한 글 하나. 신뢰도와 화제성은 여기서 기사 수를 세어 구한다. |
| `event_updates` | 소식에 붙은 공식 발표. 상세 화면의 "공식 발표 원문"이 된다. 기사는 넣지 않는다. |
| `chroma_chunks` | 비슷한 글을 찾는 데 쓴다. `article`은 원문 조각, `card`는 한국어 요약이다. |

## 정한 이유

- **`articles.url`은 겹치지 않게 한다.** 같은 글을 1분마다 다시 읽어도 한 번만 저장된다.
- **`published_at`과 `changed_at`을 나눈다.** 새 소식과 지난 소식은 발표 시각(`published_at`)으로, 알림은 화면에 올라온 시각(`changed_at`)으로 정한다. `changed_at`은 카드를 새로 썼을 때만 바꾼다. 신규 카드, 후속 내용 추가, 기사로 만든 카드를 공식 발표로 다시 쓴 경우다.
- **`place`와 `major`는 저장하지 않는다.** 시간이 지나거나 기사가 늘면 바뀌므로 요청 때 계산한다.
- **비교 표는 `compare_json`에 통째로 둔다.** 항목별로 검색할 일이 없다.
- **GDELT 기사의 `published_at`에는 기사 발표 시각을 넣고, 없으면 GDELT가 찾은 시각을 넣는다.** 파일 하나를 확인하니 발표 시각(`PAGE_PRECISEPUBTIMESTAMP`)이 있는 기사는 약 60%였다. 시간대가 적혀 있지 않으므로 UTC인지는 만들 때 확인한다.
- **언론사 기사의 본문은 저장하지 않는다.** 제목과 링크만 둔다. 본문은 공식 발표만 Chroma에 넣고, 중간에 자르지 않고 전문을 넣는다.
- **`relation`의 `후속`은 공식 발표에만 쓴다.** 언론 기사는 `신규` 아니면 `중복`이다.
- **회원과 대화 표는 없다.** 회원가입이 없고, 대화는 브라우저에만 둔다.
- **시각은 UTC로 저장한다.** 응답할 때 한국 시각으로 바꾼다.
- **소식은 지우지 않는다.** 화면에서 빠진 소식도 채팅에서 찾을 수 있어야 한다.

## 응답으로 바꾸는 법

| API의 값 | 가져오는 곳 |
|---|---|
| `updates[]` | `event_updates` → `articles.url`, `sources.name`. `label`은 발표 시각과 `change_ko`로 만든다. |
| `related[]` | `articles` 중 출처가 `news`인 것. 언론사마다 하나씩, 큰 언론사 먼저 최근 순 3개 |
| `compare[]` | `events.compare_json` |
| `sources[].ok` | `last_error`가 비어 있으면 참 |

## 찾기 빠르게 할 인덱스

`events(published_at)`, `events(changed_at)`, `articles(event_id, published_at)`, `articles(state)`
