# 경제 뉴스 관제실 DB 연동 안내

[통합 실행 안내](../docs/실행안내.md) · [API와 예시](../docs/API명세서.md) · [저장 구조](../docs/ERD.md) · [검증 기록](../docs/검증결과.md#d2-최종-코드-대조)

| 실행 위치와 진입점 | 데이터와 역할 |
|---|---|
| 루트 `uv run start.py` | 설치 후 [launch](app/launch.py)가 로컬 설정을 확인하고 공시를 준비한다. 웹 화면, 실제 모델 API와 `app.news_loop --service --sync --daily` 작업자를 함께 실행한다. |
| 서버 `python -m app.deploy_server` | [배포 환경](../docs/deploy/실행안내.md)에서 백엔드와 작업자를 실행한다. 운영 화면은 [CI](../.github/workflows/ci.yml)가 서버 이미지 생성 전에 Vercel에 배포한다. [시스템 구성도](../docs/diagrams/NewsControlRoom_System.png) |
| `app.main:create_rngd_app` | 실사용 DB를 읽고 모델 검색·답변을 제공한다. 이 팩터리만 실행하면 수집 작업자는 없다. |
| `app.main:app` / `app.main:create_demo_app` | 각각 실사용 DB 조회용과 임시 합성 예시용이다. 실제 생성기를 연결하지 않는다. |

공식 카드와 공시 판정은 `news.sqlite3`에서 관리한다. [공시 전용 Chroma](app/filing_index.py)의 `company_knowledge`는 사업·위험 문단을 저장한다. [질문 처리기](app/passages.py)는 긴 공식 원문의 `article` 조각만 별도 `chroma_chunks`에 남긴다. 제목·요약 벡터는 메모리에 둔다. `pending_index()`로 카드를 상시 색인하는 예전 실험과 구분한다.

[팀 인계 안내](../docs/인계리허설.md)에서 시연할 서버와 데이터를 먼저 고른다. 기존 DB를 열지 않고 서버부터 확인하려면 아래 [임시 데모 서버](#처음-확인할-때는-임시-데모-서버)를 실행한다. 다음 초기화 명령은 저장소 최상위 폴더에서 시작하고 로컬 DB 파일을 생성하거나 갱신할 수 있다. Python 3.12 환경에서 검증했다. SQLite는 표준 라이브러리로 실행되고 Chroma와 테스트 도구는 uv.lock으로 설치한다.

```powershell
cd backend
uv sync --frozen
uv run python -m app.db
uv run python -m app.seed_demo
uv run python -m app.db --demo
uv run pytest -q
```

실제 수집 DB는 data/news.sqlite3, 데모는 data/demo.sqlite3다. 새 DB는 v4로 초기화한다. 기존 v1~v3는 열 때 자동으로 변경하지 않는다. 기사 처리기를 쓰려면 [복원본을 v4로 전환](#복원한-파일을-v4로-전환)한다. 모르는 스키마나 다른 모드의 DB에 덮어쓰지 않는다. 이 브랜치 이전의 인수인계용 SQL로 만든 실험 파일은 별도 보관하고 새 경로를 쓴다. 데모는 frontend의 5건을 옮긴 시연용 스냅샷이다. 시각은 첫 실행에 맞추고 12시간 이후 시드 명령을 다시 실행하면 날짜를 옮긴다. 원문 전문과 실제 수집 결과가 없다.

Windows에서 시험용 파일을 옮길 때 경로가 길어 `WinError 3`이 나면 새 PowerShell에서 쓰기 가능한 짧은 임시 폴더를 사용한다. 아래는 `C:\workspace`에 쓸 수 있는 경우의 예다. `backend` 폴더에서 실행한다. 창을 닫으면 기존 환경변수로 돌아간다.

```powershell
$testTemp = New-Item -ItemType Directory -Path (Join-Path 'C:\workspace' ('d2-' + [guid]::NewGuid().ToString('N').Substring(0,6)))
$env:TEMP = $env:TMP = $env:TMPDIR = $testTemp.FullName
uv run --frozen python -m pytest -q -rs -p no:cacheprovider
```

## 관심 기업 통합 시연

`backend`에서 [엔비디아 공시 문단 준비](#엔비디아-공시-문단-준비)를 먼저 확인한다. Git에는 공시 본문이 없다. 원문을 가져오거나 [검증된 문단 파일 한 개](../docs/인계리허설.md#3-엔비디아-시연)를 준비한다. 시연 명령은 검증된 289문단 파일을 읽고 새 폴더에 시연 DB와 공시 색인을 만든다. 키나 외부 호출은 필요 없다.

```powershell
uv run --frozen python -m app.briefing_demo
```

1. 브라우저에서 `http://127.0.0.1:8012/demo`를 연다. 2023년 10월 17일 BIS 발표 카드가 보인다. **엔비디아 · NVDA**를 선택하면 간접 관련 이유와 불확실한 점, BIS 발표와 SEC 공시 링크가 나온다. 새로고침하면 선택한 기업만 유지된다.
2. 세 질문을 왼쪽부터 누른다. 연결 이유와 추가 확인 사항은 각각 근거 2개다. 수출 중단 여부는 주어진 자료로 확인할 수 없어 근거 0개로 보류한다.
3. 서버를 `Ctrl+C`로 끝내고 첫 실행 때 출력된 `--resume briefing-…`을 같은 명령 뒤에 붙인다. 같은 카드와 근거가 한 번씩 보여야 한다. 이전 대화는 복원하지 않는다. 첫 실행과 재개 모두 준비된 공시 파일이 필요하다.
4. 새 시연은 `--resume` 없이 시작한다. 폴더는 `data/filings/briefing-…`에 남는다. 기존 5건 예시, 실사용 DB, 2.5 색인과 분리된다. **과거 사례 1건**만 다루는 [확인용 화면](app/briefing_demo.html)이다. 팀 React 화면은 따로 검증한다.

[시연 코드](app/briefing_demo.py)는 고정 시험 벡터로 `risk-151`을 찾고 정해진 판정과 답변을 쓴다. 검색 결과가 다르면 시연을 중단한다. 검색 정확도와 모델 품질은 이 결과로 판단할 수 없다. 공시 파일이 없는 새 환경에서도 아래 [생성기 시험](tests/test_rngd_answer.py)과 [통합 시험](tests/test_briefing_flow.py)은 합성 자료로 실행할 수 있다.

```powershell
uv run --frozen python -m pytest -q tests/test_rngd_answer.py tests/test_briefing_flow.py
```

### Gemma 질문만 실제로 확인하기

[질문 실험](app/answer_experiment.py)은 시연 원문을 준비한 PC의 `backend` 폴더에서 실행한다. 5.1 시연 서버를 따로 실행할 필요는 없다.

```powershell
uv run --frozen python -m app.answer_experiment
```

위 명령은 키를 읽거나 외부 모델을 호출하지 않는다. `preflight`와 `risk-151`이 나오면 준비가 끝났다. 실제 호출이 필요할 때만 다음 명령을 한 번 실행한다.

```powershell
uv run --frozen python -m app.answer_experiment --run
```

- 저장한 서버 키를 사용하며 설정이 없으면 중단한다. 키를 채팅이나 명령 인자에 넣지 않는다. [2.5 연결](app/rngd_experiment.py)의 모델·주소 검증과 호출 장부를 공유한다. 자동 재시도 없이 한 번 실행할 때 최대 3회다.
- 임시 SQLite에 FY2023 공시를 검증·등록하고 2023년 10월 BIS 발표 예시와 미리 정한 `risk-151`을 연결한다. 이 실험에서는 검색과 관련성 판정을 다시 측정하지 않는다. `/ask`를 통해 사건 요약·공시 문단·검증된 이전 문답으로 Gemma에 질문한다. 뉴스와 공시는 실사용 DB에 쓰지 않는다. 실사용 DB의 `model_calls`에는 실제 호출이 기록된다.
- [사전 기준](../docs/개발기록.md#작업-514-gemma-질문-검증)에 따라 관련 이유, 후속 제품명, 확인할 수 없는 실제 조치, 매수 요청을 검사한다. 마지막 요청은 모델로 보내기 전에 차단한다. `[예시]`는 시연 데이터 표시다. `mode=live`와 호출 장부에서 실제 호출을 확인한다. `ms`는 생성기 처리 시간으로 장부의 통신 시간과 다를 수 있다.
- 결과는 `data/filings/answer-*.json`에만 남기고 커밋하지 않는다. 종료 0은 자동 검사 통과, 1은 준비·실행 오류, 2는 답변 기준 미충족이다. `checks_passed`가 참이어도 두 자료의 시점과 인과관계는 직접 대조한다. 실행 환경에 따라 긴 임시 경로 문제가 생기면 pytest에 **비어 있는 새 전용 경로**를 `--basetemp`로 지정한다.

### 실제 질문 생성기를 켜는 경우

`app.main:app`은 기본으로 외부 모델을 호출하지 않는다. 실제 질문을 처리할 때만 [RNGD 설정](#rngd-설정과-연결-점검)을 확인한 뒤 아래 서버를 선택한다. **실사용 DB**를 열고 요청마다 호출량을 기록한다. 질문, 검증된 대화 이력, 사건 요약, [질문에 맞춰 찾은](#질문마다-자료-찾기) 공식 원문 발췌와 공시 문단이 설정한 모델 서버로 전달된다. 검색할 때는 질문과 원문 문단을 임베딩 모델에도 보낸다. 시연 데이터를 자동 등록하지 않는다.

```powershell
uv run --frozen uvicorn app.main:create_rngd_app --factory --host 127.0.0.1 --port 8000
```

[질문 생성기](app/rngd_answer.py)는 일반 질문과 기업 질문의 근거를 번호로 전달한다. 모델이 만든 링크는 허용하지 않는다. 출처는 서버가 검증한 자료에서 가져온다. 설정 누락이나 모델 장애 시 생성이 필요한 질문은 503이 된다. [오류와 보류의 차이](../docs/API명세서.md#기업-질문-생성기)를 참고한다.

## 엔비디아 공시 문단 준비

[SEC 접수 내역](https://www.sec.gov/Archives/edgar/data/1045810/000104581023000017/0001045810-23-000017-index.htm)과 [FY2023 10-K 원문](https://www.sec.gov/Archives/edgar/data/1045810/000104581023000017/nvda-20230129.htm)을 기준으로 한다. `nvda-fy23` 버전 1은 사업 107개와 위험 요인 182개, 총 289개 문단이다. 수출 통제 검색에서 찾을 문단은 **Item 1A의 `risk-151`**로 미리 지정했다. `business-20`은 제품 설명이다. 번호는 각 항목의 본문 순서이며 검색 순위와 무관하다.

`backend` 폴더에서 실행한다. 키와 네트워크는 필요 없다.

```powershell
# 이 PC에 준비된 시연 DB와 문단 파일 확인
uv run --frozen python -m app.company_knowledge
# 다른 PC에서 처음 등록하거나 같은 문단 파일을 복원할 때만 실행
uv run --frozen python -m app.company_knowledge --source .\data\nvda-20230129.txt
```

- **입력**은 SEC 원문을 브라우저에서 열어 본문을 복사한 UTF-8 일반 텍스트다. `ITEM 1. BUSINESS`부터 `ITEM 1B. UNRESOLVED STAFF COMMENTS` 제목까지 포함한다. 쪽 번호, 표, 목차 표시를 임의로 제거하지 않는다. HTML 코드나 PDF 변환본은 지원하지 않는다. [문단 구분 정보](app/nvda_fy23.json)는 이 공시 한 건의 화면 행 길이와 제거·연결 위치, 검증용 해시를 담는다. 공백을 정리한 내용이 기준과 다르면 저장 전에 멈춘다.
- **저장**은 일반 뉴스 DB와 분리한다. `data/filings/nvda.sqlite3`의 `companies`와 `company_documents`에는 회사와 문서 버전 정보를 둔다. 문단은 옆의 `nvda.sqlite3.filings/`에 내용 해시별 JSON으로 보관한다. 두 항목은 Git에서 제외되므로 백업·이동할 때 함께 보관한다. 원문과 문단 파일을 커밋하지 않는다.
- **시각**은 SEC에 표시된 접수 시각 2023-02-24 17:23:43 미국 동부 표준시를 UTC 22:23:43으로 변환해 `published_at`의 대체값으로 사용한다. 실제 배포 시각은 미확인이다. 시연의 기준 사건은 같은 해 10월 17일이다.
- **재사용**은 `load_version(db, 1)`로 한다. `register_version`은 검토한 전체 문단 묶음만 받는다. 정정 시에는 새 원문 URL, 다음 버전, 더 늦은 공개 시각을 지정한다. 이전 버전은 그대로 남는다. 정정 일부를 자동 병합하지 않는다. 같은 버전의 다른 내용이나 손상된 문단 파일을 감지하면 중단한다.

## 기업 관련성 판정 시연

3.1은 한 사건 버전과 기업 한 곳을 대상으로 [입력과 결과](../docs/API명세서.md#c-기업-분석-결과와-두-근거)를 검사한다. 다음 명령은 `backend`에서 실행한다. 키, 외부 서버와 DB가 필요 없다.

```powershell
uv run --frozen python -m app.demo_matches
uv run --frozen pytest -q tests/test_matches.py
```

[고정 응답 예시](app/demo_matches.py)에서는 미국 수출 통제 발표와 엔비디아 공시 요약을 넣는다. 정해 둔 응답에서 후보 1번을 고르면 `article_id=1`과 `nvda-fy23` 버전 1의 `risk-151`이 연결된다. 이 예시는 AI의 실제 예측이나 정확도 측정에 사용하지 않는다.

- [judge](app/matches.py)는 서버가 가진 `MatchInput`, 검색 함수 `lookup`, 생성 함수 `generate`를 받는다. 기본 모델이나 자동 대체 응답은 없다. 실제 모델을 붙일 때도 시연용 응답이 섞이지 않게 호출자가 두 함수를 지정한다.
- `lookup`에 `company_id`와 `event_at`을 전달한다. 공시 검색의 `index.search`에 질의 벡터를 먼저 묶으면 같은 형식으로 사용할 수 있다. 검색 결과가 비었거나 시각·기업·후보가 맞지 않으면 생성 요청을 보내지 않는다.
- `generate`는 프롬프트 문자열을 받아 JSON 문자열을 돌려준다. 서버가 부여한 1부터 시작하는 후보 번호만 인용할 수 있다. 반환값은 `MatchResult.model_dump(mode="json")`으로 확인한다.
- 위 시연은 입력과 후보 목록까지만 확인한다. 저장과 재조회는 아래 방법으로 따로 시험한다.

## 두 출처 검증과 저장

3.2의 [저장 모듈](app/match_store.py)은 SQLite v3 이상과 등록한 공시 문단 파일을 사용한다. 아래 [시험](tests/test_match_store.py)은 임시 DB에서 실행되며 개인 키와 실제 공시 파일이 필요 없다.

```powershell
uv run --frozen pytest -q tests/test_match_store.py
```

서버에서 사용할 순서는 다음과 같다. `db`는 기사·카드·기업·공시를 등록한 v3 이상 DB다. `lookup`과 `generate`는 위에서 설명한 두 함수다. 조회와 생성을 마친 뒤에만 쓰기 잠금을 건다.

```python
from app.match_store import load_match_input, store_match, visible_match
from app.matches import judge

key = (event_id, revision, company_id)
event = load_match_input(db, *key)
result = judge(event, lookup=lookup, generate=generate)
match_id = store_match(db, result)
checked = visible_match(db, *key)
```

- `store_match`는 키당 한 번만 추가한다. 같은 키가 있으면 SQLite 제약 오류가 나며 기존 판정을 유지한다. 유효하지 않은 근거, 문단 파일 누락, 저장 오류는 호출자에게 전달된다. 이번 저장 전체가 취소되며 일반 카드는 유지된다.
- `visible_match`는 현재 카드의 직접·간접 결과와 모든 근거를 다시 대조한다. `checked.article`은 해당 버전의 기사, `checked.paragraphs`는 그 기사와 짝지은 공시 문단들이다. 연결 이유는 `checked.result.reason_ko`, 추가 확인할 점은 `checked.result.unknown_ko`에 있다. 문단 본문은 서버 내부 검증용이다.
- 조회 결과 `None`은 표시 가능한 연결이 없다는 뜻이다. 보류·실패·무관은 DB에서 각각 구분하며 실제 SQLite 오류는 호출자가 처리한다. 일반 분석 작업에서는 아래 `ensure_match`를 사용한다. 목록 API는 4.1에 연결했고 React 화면이 이 API를 조회한다.

## 대표 공시 근거

대표 문단은 사건 원문과 함께 연결 이유를 설명하는 데 충분한 공시 문단이다. 예를 들어 검색 후보 1이 기업 소개, 2가 특정 제품의 수출 제한이라면 판정자는 `candidate_numbers=[2, 1]`로 2번을 우선 지정할 수 있다. 보조 근거는 그 뒤에 둔다. 두 문단을 합쳐야만 설명할 수 있으면 `relation=null`과 빈 배열로 보류한다.

- **분석 담당** — 모델 프롬프트와 수동 판정 모두 같은 규칙을 쓴다. `evidence_pairs`를 집합으로 바꾸거나 문단 ID로 정렬하지 않는다. 서버는 번호·순위·개수와 각 원문을 검증한다. 문장의 의미가 근거와 맞는지는 별도 평가한다.
- **서버 담당** — v3는 `event_companies.evidence_count`와 `match_evidence.evidence_rank`를 판정과 함께 저장한다. `checked.primary`를 카드와 기업 질문의 공통 공시 근거로 쓴다. 개수가 다르거나 순위가 1부터 연속되지 않으면 다른 문단으로 대체하지 않는다.
- **화면 담당** — 출처는 기존과 같이 사건 원문과 대표 공시 한 쌍이다. 응답 필드 추가는 없다. 근거를 확정할 수 없을 때 해당 연결은 목록에서 빠지고 기업 질문은 `insufficient_evidence`로 응답한다. 공시 파일을 열 수 없는 장애는 기존 오류 처리를 유지한다.

[근거 순위 검증](tests/test_evidence_order.py) · [DB 변경 SQL](migrations/003_evidence_order.sql) · [기존 데이터 전환](#복원한-파일을-v4로-전환)

## 판정 공유와 정정 처리

[3.3 분석 작업](app/match_jobs.py)은 `event_id`, `revision`, `company_id`가 같은 결과를 공유한다. 사용자 ID나 브라우저 선택 목록은 저장하지 않는다. 아래 함수는 단독 호출 예시다. [6.5 자동 처리](#65-뉴스-자동-처리-작업자)는 발행 후 준비 상태를 확인하는 경로에서 같은 판정과 저장 규칙을 사용한다.

```python
from app.match_jobs import correction_targets, ensure_match
from app.match_store import visible_match

# 분석 작업에서만 호출한다. lookup은 해당 사건의 질의 벡터를 준비한 검색 함수다.
key = (event_id, revision, company_id)
ensure_match(db, *key, lookup=lookup, generate=generate)

# 화면에 전달할 때는 저장된 결과만 확인한다.
checked = visible_match(db, *key)

# 정정본 등록과 색인을 마친 뒤 해당 문서를 인용한 사건만 다시 판정한다.
for target in correction_targets(db, company_id, document_id, document_version):
    ensure_match(db, *target, lookup=lookup_for(target), generate=generate)
```

`lookup_for(target)`은 호출 측이 제공할 함수다. 사건마다 알맞은 검색 함수를 돌려주며, 호출 여부를 확인하기 전에 임베딩 비용이 들지 않도록 실제 벡터 계산은 `lookup`이 실행될 때 한다.

| 상황 | 동작 |
|---|---|
| 새 키 또는 처리 대기 | 한 분석 프로세스 안에서 같은 키의 작업은 순서대로 처리한다. 결과가 생긴 뒤에는 추가 검색·생성 없이 다시 읽는다. |
| 기사 링크만 추가 | 버전이 유지되어 기존 결과를 사용한다. 무관·보류·실패도 조회 때 다시 분석하지 않는다. |
| 후속 카드 발행 | 이전 기록은 이력으로 보관하되 현재 카드에서는 제외한다. 뒤늦은 예전 결과도 저장하지 않는다. |
| 정정본 등록 | 현재 카드 중 이 문서의 이전 판본을 인용하고 사건 당시 정정본이 유효했던 판정만 다시 검토한다. 여러 문단을 인용해도 한 번이다. 판정과 근거는 한 트랜잭션으로 교체한다. |
| 보류·실패 후 재시도 | 자료 보완 후 보류 건은 기존 `retry_unresolved=True`로 처리한다. 실패 건은 아래에서 최신 실패 목록을 조회한 뒤 한 건씩 선택한다. 무관은 그대로 유지한다. |

생성 중 카드·유효 공시·기존 판정이 바뀌면 계산한 결과를 버리고 현재 표시 가능한 결과만 반환한다. 결과가 없는 최신 키는 다음 작업에서 다시 요청한다. 자동 예약·재시도는 제공하지 않는다. 여러 프로세스에서 동시에 시작한 모델 호출은 중복될 수 있다. SQLite 쓰기 직전 다시 확인해 먼저 확정된 판정을 보호한다.

```powershell
uv run --frozen pytest -q tests/test_match_jobs.py
```

### 실패한 기업 판정 복구

예를 들어 공시 v2를 반영하다가 모델 호출이 실패하면, v1의 근거는 숨겨지고 판정에 `failed`가 남는다. `correction_targets`는 이전 근거를 인용한 판정을 찾기 때문에 이미 실패한 건은 여기서 빠진다. [복구 작업](app/match_recovery.py)은 현재 사건 버전의 실패 판정에서 직접 찾는다. [재현 시험](tests/test_match_recovery.py)과 [감사 기록](../docs/개발기록.md#작업-f-검증)을 참고한다.

**1. 조회** — 기존 분석 작업자의 `db`에서 호출한다. 이 단계는 모델을 부르거나 Chroma를 열지 않는다. 첫 분석 실패도 포함되므로 정정 실패 여부는 담당자가 작업 기록과 대조한다.

```python
from app.match_recovery import failed_targets, retry_failed

rows = failed_targets(db, company_id="nvda", limit=50)
for row in rows:
    print(row.match_id, row.key, row.judged_at)
# 다음 페이지를 보려면 마지막 match_id를 after_id로 지정한다.
```

**2. 한 건 복구** — 장애가 해소되고 사건 시점에 유효한 정정본의 색인이 준비된 뒤 실행한다. `index`는 같은 DB의 공시 전용 `FilingIndex`, `settings`는 해당 임베딩 모델과 차원에 맞는 `RngdSettings`다. 아래 호출은 실제 설정을 쓰면 외부 요청이 발생한다. 목록의 `selected_id`를 담당자가 직접 고른다.

```python
def recover_selected(db, rows, selected_id, index, settings):
    target = next(row for row in rows if row.match_id == selected_id)
    return retry_failed(db, target, index=index, settings=settings)
```

| 반환 상태 | 의미와 다음 확인 |
|---|---|
| `done` | `relation`이 직접·간접이면 최신 검증 근거를 저장한다. 무관이면 근거를 남기지 않는다. |
| `held` | 근거 부족으로 보류한다. 실패 목록에서는 제외한다. |
| `stale` | 선택한 실패가 이미 변경됐거나 실행 도중 사건·공시가 바뀌었다. 이전 결과를 덮어쓰지 않는다. 다시 조회한다. |
| `limited` | 공유 호출 한도나 이 판정의 재시도 제한에 걸렸다. 이미 전송한 요청은 사용량에 남는다. |
| `failed` | 공시 미준비, 조회 실패, 모델 장애 또는 응답 검증 실패다. 이전 근거를 노출하지 않는다. 재실행 전에 원인을 확인한다. |

**한도와 운영 범위** — 이 복구 함수는 한 번에 한 건을 처리한다. 질의 임베딩 1회와 생성 1회까지 허용하고 HTTP 자동 재시도는 끈다. `model_calls`에 `embed.recovery.<match_id>`, `generate.recovery.<match_id>`로 실제 시도를 기록한다. 같은 DB·한도 그룹·한도 구간에서 동일 판정은 임베딩 예약 최대 2건이다. 실패·전송 결과 미확인도 포함한다. 잔여 2회 미만이면 시작하지 않는다. 두 자리를 미리 차감하지 않으므로 도중에 다른 호출이 남은 한도를 쓰면 생성 전에 중단할 수 있다.

기존 `ensure_match(..., retry_unresolved=True)`는 개발용 재판정 경로이며 F의 횟수 제한을 적용하지 않는다. 실패 복구 자동 반복에 쓰지 않는다. 시연은 기존처럼 분석 프로세스 하나를 사용한다. 같은 프로세스에서 동시에 고른 동일 실패는 키 잠금과 판정 시각으로 다시 확인한다. 별도 프로세스끼리는 중복 전송될 수 있지만 한도는 같은 DB 안에서 함께 계산한다. 운영자용 Python 함수만 제공하며 HTTP 복구 경로나 주기 실행은 추가하지 않는다.

```powershell
uv run --frozen pytest -q tests/test_match_recovery.py
```

## 공시 전용 검색

[공시 색인 모듈](app/filing_index.py)은 SQLite에 등록된 공시 문단만 Chroma의 `company_knowledge`에 넣는다. `search`는 외부에서 받은 사건 벡터로 조회하며 뉴스를 저장하지 않는다. 반환값은 [API 명세 B](../docs/API명세서.md)의 후보 문단 목록이다. 유사도만으로 기업 관련성을 확정하지 않는다.

```powershell
# backend에서 실행. 임시 DB와 고정 벡터를 사용하므로 키와 공시 원문 파일이 필요 없다.
uv run --frozen pytest -q tests/test_knowledge.py
```

다음은 [등록한 시연 DB](#엔비디아-공시-문단-준비)를 가진 서버에서 호출하는 예다. `embed`는 문단 하나를 벡터로 바꾸는 함수다. `news_vector`도 같은 모델로 생성해야 한다. 실제 서버 호출은 2.5에서 별도로 검증한다.

```python
from app.company_knowledge import COMPANY, DOC_ID
from app.filing_index import FilingIndex

# 서버 시작 시 한 번 열고 종료할 때 닫는다.
index = FilingIndex(db, model=model, dimension=dimension)
try:
    # 공시가 추가되거나 바뀔 때만 색인 작업자 한 곳에서 실행한다.
    index.index_version(COMPANY, DOC_ID, 1, embed=embed)

    # 사건별 검색은 공시를 다시 등록하지 않는다.
    hits = index.search(news_vector, company_id=COMPANY, event_at=event_at, limit=5)
finally:
    index.close()
```

- **보관** — 기본 폴더는 `*.knowledge.chroma`로 기존 기사·카드용 `*.chroma`와 분리된다. 모델이나 차원이 달라지면 별도 폴더를 지정한다. 시험용 고정 벡터는 임시 경로에서만 사용한다.
- **등록** — 기업·문서·버전·문단 ID 조합으로 저장한다. 동일 버전의 정상 문단은 다시 임베딩하지 않는다. 정정본은 이전 버전과 본문이 같은 문단의 벡터를 재사용하면서 새 출처를 기록한다. 기본 32개 단위로 쓰며 2.5 실험은 16개씩 저장하므로 실패한 묶음은 재실행할 때 다시 계산할 수 있다.
- **검색** — `event_at`에는 시간대가 있는 ISO 8601 시각을 준다. SQLite에서 해당 기업의 사건 시각 이하 문서 중 문서별 마지막 버전을 고른다. 허용된 ID로 후보를 제한한 뒤 코사인 유사도로 검색하고 본문·메타데이터·버전을 재검증한다. 시연 규모에서는 매번 해당 문단 파일을 읽는다. 대량 공시에서 성능은 미측정이다.
- **누락과 장애** — 당시 등록된 공시가 없으면 빈 목록이다. 공시가 있어도 색인이 덜 끝났거나 확인한 근거가 달라지면 `IndexUnavailable`로 중단한다. 이전 판본으로 대신 답하지 않는다. 일반 뉴스 조회 경로에서는 이 색인을 열지 않는다.

## 2.5 실제 공시 검색 실험

[측정 기록](../docs/RNGD-2.5.md) · [실행 코드](app/rngd_experiment.py) · [시험](tests/test_rngd_experiment.py)

[공시 등록](#엔비디아-공시-문단-준비)을 끝낸 뒤 `backend`에서 실행한다. 전용 폴더 `data/filings/rngd25.chroma`는 한 번에 한 프로세스만 연다. 저장된 문단과 모델·차원이 일치해야 재사용한다.

```powershell
uv run --frozen python -m app.rngd_experiment
```

기본 모드는 모델 호출 없이 `before.verified`, `remaining`, `next`와 벡터 크기를 검사한다. 첫 실행이면 빈 색인이 만들어질 수 있다. 완료된 문단은 재요청하지 않는다. 벡터를 삭제하거나 초기화할 필요가 없다.

실습용 서버에 접속이 허용된 환경에서 프로젝트 키와 공유 호출 잔량을 확인한 후에만 실제 실행한다. 환경변수와 `backend/.env`에 키가 없으면 실험을 중단한다. 명령줄에 값을 쓰지 않는다.

```powershell
uv run --frozen python -m app.rngd_experiment --run
```

- 공시를 16개씩 묶어 한 요청으로 전송한다. 응답 번호·개수·벡터를 검증하고 완전한 묶음만 저장한다. 실험 중 자동 재시도는 0회다. 로컬 한도는 실제 전송 시도별로 `data/news.sqlite3`에 기록한다. 날짜·팀 한도는 서버 운영자와 별도로 확인한다.
- 재개방 후 같은 버전의 재색인 요청이 0건인지 확인한다. 전체가 준비된 뒤에만 질의 벡터를 한 번 만들고 상위 5개를 Gemma에 전달한다. 뉴스 벡터와 판정은 서비스 DB에 등록하지 않는다.
- 실험 결과는 `data/filings/experiment-*.json`에 실행별로 남긴다. 비정상 강제 종료 시 JSON이 없을 수 있어 DB와 기본 모드로 재확인한다. 종료 코드 1은 실행 오류, 2는 분류 또는 근거 기준 미달이다. 실행이 끝나도 대표 문단이 설명을 뒷받침하는지 사람이 확인한다. 원문·키·DB와 실행 로그를 통째로 커밋하지 않는다.

같은 PC에서 `before.verified`가 289이고 기존 색인이 유효하면 `--run`으로 질의 임베딩과 생성 각 1회만 요청한다. 지시문 2판부터 `prompt_version`을 기록한다. `requests`의 `ok`는 호출 성공을 뜻한다. `judgment.state`가 `failed`이면 `rejection_code`를 확인한다. 예를 들어 `markdown_fence`는 허용되지 않은 코드 블록, `invalid_reason_ko`는 이유 문장 형식 오류, `duplicate_or_unknown_candidate`는 중복되거나 범위 밖인 근거 번호다. 4판은 언어 표시가 없거나 JSON인 완전한 코드 블록 하나의 바깥 표시만 제거하며 이 경우 `json_fence=true`를 기록한다. 안쪽 JSON 객체에는 동일한 검사를 적용한다. 5판부터 필드 검증이 실패하면 `diagnostic`에서 누락, null, 빈 값, 잘못된 형식 등을 구분한다. `unverified_label`과 `unverified_numbers`는 진단 전용이며 판정에 사용하지 않는다. 진단에는 모델의 원문이나 임의의 필드명을 남기지 않는다.

### 직접·간접·무관 세 사례 재시험

3판부터 [미리 정한 합성 사건 세 건](../docs/RNGD-2.5.md#3판-사전-기준)을 비교한다. 사건에서 당사자를 먼저 확인하고 그다음 공시에서 제품·지역·조건을 대조한다. 단순한 업종 일치만으로 연결하지 않는다.

```powershell
uv run --frozen python -m app.rngd_experiment --suite
uv run --frozen python -m app.rngd_experiment --suite --run
```

첫 줄은 진단용이다. 공시 289개가 모두 유효해야 하며 미완성 색인은 위의 단일 실험으로 먼저 준비한다. 둘째 줄은 질의 임베딩 3회와 생성 3회까지 사용하며 문단을 재색인하지 않는다. 전송 실패 시 중단하며 오분류와 잘못된 응답 형식은 기록하고 다음 사례를 진행한다. `--suite` 없이 `--run`만 주면 기존 수출 통제 한 건을 실행한다.

- 결과 파일의 `cases`에서 `expected_label`과 `judgment.relation`을 비교한다. `expected_relation`은 두 값이 일치하고 판정이 완료되었는지 나타내는 참·거짓 값이다. 정답과 목표 ID는 모델 입력에 넣지 않는다.
- `passed`는 직접·간접의 경우 기대 분류 및 목표 문단 검색·인용을 확인하고 무관은 기대 분류 및 인용 0건을 확인한다. `held`와 `failed`는 통과할 수 없다. `--run`의 종료 코드 0은 자동 검사 통과, 1은 실행 오류, 2는 분류 또는 근거 기준 미달이다. 대표 문단의 설명력과 시간 관계를 사람이 별도 확인한다.
- 전용 실험 파일에는 합성 사건과 검증된 판정이 남는다. 실시간 기사와 사용자 관심 종목은 실험에 사용하지 않는다.

## RNGD 설정과 연결 점검

### 키 최초 설정과 재사용

- Windows에서 backend의 가상환경을 준비한 뒤 [setup-key.cmd](setup-key.cmd)를 한 번 연다. 다른 환경에서는 backend에서 `uv run --frozen python -m app.project_key`를 실행한다. 숨김 입력란에서만 키를 입력한다. 설정 확인만 하며 외부 요청은 없다. 빈 입력은 취소한다.
- 요청한 실습 방식에 맞춰 키를 이 PC의 `backend/.env`에 평문으로 보관한다. Git 제외 대상이지만 폴더 전체를 복사하면 포함될 수 있다. 팀원은 각자 설정하고 .env를 공유하거나 프론트 환경에 넣지 않는다. 기존 키를 바꾸려면 해당 파일의 RNGD_API_KEY만 수정한다. 같은 이름의 프로세스 환경 변수가 파일보다 우선한다. 명시적으로 빈 환경 변수는 파일 값을 가린다.
- 로컬 통합 실행은 저장된 키가 없으면 최초 입력을 받는다. 개별 서버와 실험은 저장된 설정을 사용하는 것이 기본이다. 배포 앱은 서버 환경변수를 사용한다. 유효성은 실제 응답으로 확인한다. 시연 스크립트는 해당 단계 설명을 따른다.

### 6.5-A.1 같은 뉴스로 비교하기

승인된 재검증은 에이전트가 backend의 가상환경에서 `python -m app.quality_trial --auto`로 직접 수행한다. Windows의 [verify65a1.cmd](verify65a1.cmd)도 `--auto`를 지원한다. 창을 열어 두거나 키를 재입력할 필요가 없다.

- `--auto`는 로컬 모의 시험 → 기존 실측과 SQLite 장부 검산 → 저장한 설정과 지정된 모델 주소 점검 → 새 실측 순으로 한 번 실행한다. 같은 자료와 장부가 있는 실험 PC용이다. 모의 시험은 별도의 임시 DB를 쓴다. 이전 결과가 없으면 해당 항목만 absent다.
- `data/check65a1/automation.json`은 가장 최근 실행의 요약이다. offline, previous, live를 따로 읽는다. 접속 확인은 인증 정보 없이 지정 서버의 모델 목록에만 요청한다. 설정이나 접속 확인이 실패하면 live는 not_run이고 종료 코드는 3이다. 0은 이번 실측 검산 완료, 2는 실험 오류 또는 검토 필요를 뜻한다. 자동 재시도는 없다.
- `--check`는 모의 시험만 한다. `--live` 또는 인자 없는 Windows 실행은 저장된 키로 실측만 시작한다. 이 실험에는 6.5 원본 실행 자료가 필요하다. 새 폴더에 공시와 색인을 복사해 검사한다. 4건 × 10개 기업에 대해 검색어 임베딩 4회, 판정 35회, 질문 2회, 별도 간접 양성 대조 1회를 순서대로 실행한다. 9판과 10판 결과는 그대로 둔다. 실측을 다시 시작하면 새 호출이 발생한다. 한 번 실행하면 결과 저장·검산 뒤 종료한다. 결과는 `data/check65a1/<UTC>/report.json`에 있다. measured는 자동 대조가 끝났다는 뜻이며 근거 품질은 [검증 결과](../docs/검증결과.md#65-a1)에서 별도로 검토한다.

저장한 원본이 있는 PC에서 `uv run --frozen python -m app.quality_trial --check`를 실행하면 숨김 입력이나 외부 요청 없이 같은 실행 경로를 모의 응답으로 검사한다. 새로 복제한 PC에는 이 표본이 없으며 이 명령은 실험 전용이다.


일반 뉴스 목록 조회와 자동 시험은 키 없이 실행할 수 있다. `app.rngd`는 생성과 임베딩 요청을 분리한다. 목록 조회는 저장된 값을 읽으며 작업자와 실제 질문 경로가 모델을 사용한다.

1. `backend`에서 `uv sync --frozen`을 실행한다. `.env`가 없을 때만 [.env.example](.env.example)을 같은 폴더에 `.env`로 복사한다.
2. 팀에 발급된 유효한 키를 서버 환경변수 `RNGD_API_KEY` 또는 로컬 `backend/.env`에만 넣는다. 환경변수가 파일보다 우선한다. 프로젝트 루트와 프론트에서는 읽지 않는다. 키를 명령행, 채팅, 스크린샷, Git에 남기지 않는다.
3. [실습 안내](https://app.notion.com/p/furiosa/RNGD-API-Endpoint-Guide-43daad725ba180cfae78ef43224ad2d2?pvs=11)에서 주소와 키 만료 여부를 확인한다. [서비스 기준 모델](app/rngd_experiment.py)은 `furiosa-ai/gemma-4-31B-it-FP8-block`과 `furiosa-ai/Qwen3-Embedding-8B`다. [실측](../docs/RNGD-2.5.md)한 임베딩 차원은 4,096이다.

```powershell
# backend 폴더에서 실행
uv run --frozen python -m app.rngd
# 서버에 모델 목록을 1회 요청할 때만 실행
uv run --frozen python -m app.rngd --models
```

첫 명령은 외부 요청 없이 설정 형식만 확인한다. 두 번째는 `GET /v1/models`에 인증 헤더를 붙여 두 모델의 등록 여부를 출력한다. 목록 조회 성공만으로 생성·임베딩 권한까지 확인할 수는 없다. 키가 없는 경우 `missing_RNGD_API_KEY`, 네트워크 문제는 `connection_error` 또는 `timeout`으로 표시한다. HTTP 401·403이면 키 기한과 접근 권한을 확인한다.

### 모델 호출량과 재시도

생성·임베딩 작업자에게 **같은 SQLite 파일을 연 Database 객체**를 전달한다. 기존 `db`가 있으면 그대로 사용한다. 호출 시에만 설정을 읽으며, DB를 생략한 채 추론을 시도하면 `database_required`로 중단한다.

```python
from app.rngd import RngdClient, RngdSettings

client = RngdClient(RngdSettings.load(), db=db)
# client.generate(prompt)는 텍스트, client.embed(text)는 숫자 벡터 한 개를 반환한다.
```

아래 값은 실습 서버의 실제 정책을 확인할 때까지 쓰는 **로컬 기본값**이다. 기존 `.env`에 항목이 없어도 적용된다. 변경할 때 [설정 예시](.env.example)에서 필요한 줄만 옮기고 모든 작업자에 같은 값을 적용한다.

| 설정 | 기본값 | 의미 |
|---|---|---|
| `RNGD_DAILY_LIMIT` | `10000` | 하루에 예약할 수 있는 생성·임베딩 시도 합계. 0이면 모두 차단 |
| `RNGD_QUOTA_SCOPE` | `team` | 같은 한도를 쓰는 작업자들의 공통 이름. 키나 개인 정보를 쓰지 않는다. |
| `RNGD_RESET_UTC` | `15:00` | UTC 기준 하루 시작 시각. 기본값은 한국 시각 자정이다. |
| `RNGD_MAX_RETRIES` | `1` | 첫 시도 이후 재전송 횟수(0~3). 1이면 최대 두 번 전송. 질문의 답변 생성에 적용한다. 뉴스 작업자, 공시 구축, 질문용 검색은 이 값과 관계없이 0회다. |

- **전송 전** 입력을 검사하고 `reserve_call`로 한 자리를 확보한다. 한도가 차면 `quota_exhausted`로 멈춘다. 진행 중이거나 실패한 시도도 포함한다. 같은 한도 구간에서 다른 PC의 별도 DB나 외부 도구로 보낸 호출은 알 수 없다. `--models`는 추론과 별개인 목록 진단으로 한 번만 보내며 여기에는 집계하지 않는다.
- **전송 후** `finish_call`이 `model_calls`에 모델명, 작업, 결과, 오류 코드, 경과 시간(ms)을 남긴다. 요청 원문과 키는 저장하지 않는다. 시간에는 응답 검사가 포함되며 재시도 전 대기는 제외된다. 예를 들어 첫 생성 요청이 시간 초과되고 다음 요청이 성공하면 `generate`와 `generate.retry1` 두 건이 남는다.
- **재시도** 시간 초과·연결 오류와 HTTP 408·500·502·503·504에서만 0.5초, 1초, 2초 순으로 기다린 뒤 다시 예약한다. 401·403·429, `Retry-After`가 있는 응답, 잘못된 JSON·벡터는 자동 재시도하지 않는다. 응답을 못 받은 첫 요청이 서버에서 처리됐을 가능성은 있다.
- **DB 오류** 예약 실패 시 전송하지 않는다. 결과 기록 실패 시 `recording_failed`로 멈추고 `started` 상태인 예약을 유지한다. 자동으로 다시 보내지 않는다. 서버 한도와 실제 사용량은 별도 확인한다.

### 수업에서 새 키를 받으면

- **주소와 모델이 그대로라면** `backend/.env`의 `RNGD_API_KEY=` 오른쪽에 새 값만 입력해 저장한다. 서버 환경변수로 관리 중이라면 그 값을 갱신한다. 환경변수가 파일보다 우선하므로 이전 키가 남아 있지 않은지 확인한다. 이미 실행 중인 프로세스는 새 설정으로 다시 시작한다.
- **주소나 모델도 달라졌다면** `.env`만 바꿔서는 실행되지 않는다. 통합 실행, 배포 서버, 작업자는 [annual_setup.py](app/annual_setup.py)에 고정된 주소와 임베딩 모델·차원만 허용하고 생성 모델은 Gemma 4로 고정한다. 코드 변경과 색인 재구축이 필요하므로 팀에 먼저 알린다. 출처가 확인된 서버에만 키를 보낸다.
- **12/28~29 SSH 직접 서빙**은 별도 실습이다. SSH 로그인 정보는 API 키 칸에 입력하지 않는다. 직접 띄운 서버가 HTTP 전용이거나 인증 방식이 다르면 현재 모듈로 연결하지 않고 실습 안내에 따라 별도로 확인한다. 12/30~31 API 사용 일정만으로 기존 키 연장 여부를 알 수 없다.

모델 목록 조회와 실제 추론은 별도 시험이다. 기존 [2.5 공시 검색 실험](../docs/RNGD-2.5.md)과 [기업 10곳 색인 기록](../docs/검증결과.md#63-최신-유효-공시와-색인)을 확인한다.

## FastAPI 서버 실행과 일반 뉴스 조회

**1.4~1.5 범위** · [API 응답 규격](../docs/API명세서.md) · [서버](app/main.py) · [공개 필드](app/schemas.py) · [단건 검증](../docs/개발기록.md#작업-14-검증) · [목록 검증](../docs/개발기록.md#작업-15-검증)

아래 명령은 저장소의 `backend` 폴더 안에서 실행한다. Python 3.12와 uv를 사용한다. `uv.lock` 기준 FastAPI 0.168.5, Uvicorn 0.58.0, Pydantic 2.14.4로 검증했다. 화면이나 API 키 없이 시험할 수 있다.

### 처음 확인할 때는 임시 데모 서버

```powershell
uv sync --frozen
uv run --frozen uvicorn app.main:create_demo_app --factory --host 127.0.0.1 --port 8000
```

- 브라우저에서 [서버 상태](http://127.0.0.1:8000/health), [GDP 카드](http://127.0.0.1:8000/events/gdp), [대화형 API 문서](http://127.0.0.1:8000/docs)를 연다. http://127.0.0.1:8000/events/missing 은 404가 정상이다.
- 실행 시점 기준으로 예시 5건을 임시 SQLite에 준비한다. 재시작하면 예시 시각도 다시 맞춰진다. Ctrl+C로 정상 종료하면 임시 DB가 정리된다. `data/news.sqlite3`와 `data/demo.sqlite3`는 열지 않는다.
- 상태 응답의 `mode`가 `demo`인지 확인한다. 이는 실제 HTTP 통신과 고정 뉴스 자료를 함께 쓰는 시연이다. 현재 기업 공시 연결은 `not_configured`다.
- 임시 API를 사용하는 React 화면은 [프론트 실행 안내](../frontend/README.md)대로 `VITE_API_URL=http://127.0.0.1:8000`을 설정한다. 서버는 기본적으로 `http://localhost:5173`과 `http://127.0.0.1:5173`의 GET·POST를 허용한다. 주소가 비어 있으면 React 자체 예시를 사용한다.

### 관심 기업 조회 API

[4.1 조회 코드](app/briefings.py) · [응답 규격](../docs/API명세서.md#d-맞춤-카드-조회) · [시험](tests/test_briefings.py)

`GET /companies`는 SQLite v2~v4에 등록한 기업의 티커와 한글 이름을 배열로 돌려준다. `GET /briefings?tickers=NVDA,AAPL`은 선택한 기업만 묶어 최신 카드와 원문 두 곳을 돌려준다. 조회 자체는 모델, Chroma, 수집기를 호출하지 않는다. 일반 데모 5건에는 기업 판정이 없어 기업 목록이 비어 있다.

**프론트 연결 시험** — `backend`에서 `uv sync --frozen`을 마친 뒤 아래 PowerShell 예시로 별도 서버를 실행한다. 임시 DB에 테스트용 기업 CHIP과 CARS, 중요도 2점짜리 사건 하나를 준비한다. 링크는 `example.org` 시험값이다. 실제 기업 분석으로 사용하지 않는다. Ctrl+C로 종료하면 임시 폴더도 정리된다.

```powershell
@"
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import uvicorn
sys.path.insert(0, "tests")
from match_cases import make_db, register
from test_briefings import save_result
from app.main import create_app

with TemporaryDirectory() as folder:
    db = make_db(Path(folder))
    register(db, "cars", "auto")
    save_result(db)
    save_result(db, ("rule", 1, "cars"), "direct", "auto")
    uvicorn.run(create_app(db), host="127.0.0.1", port=8011)
"@ | uv run --frozen python -
```

| 요청 | 확인할 값 |
|---|---|
| [기업 목록](http://127.0.0.1:8011/companies) | CARS, CHIP 두 코드 |
| [선택 해제](http://127.0.0.1:8011/briefings) | `ready`, 카드 0장 |
| [두 기업과 중복 티커](http://127.0.0.1:8011/briefings?tickers=CHIP,CARS,CHIP) | 카드 1장, CHIP 간접·CARS 직접, 기업별 근거 2개 |
| [일반 뉴스](http://127.0.0.1:8011/events) | 이 사건은 일반 목록에서 숨김 |
| [미지원 티커](http://127.0.0.1:8011/briefings?tickers=INVALID) | HTTP 422 |

일반 알림의 `checked_at`과 맞춤 목록의 시각은 따로 관리한다. `partial`은 확인된 카드만 유지하고 일부 확인 중으로 표시한다. `unavailable`은 다시 시도하도록 안내한다. `GET /companies`와 티커가 있는 `GET /briefings`에서 기업 테이블이 없는 v1 DB나 SQLite 오류는 503이다. 자동 마이그레이션은 하지 않는다.

### 질문 API 확인

[4.4 서버 코드](app/ask.py) · [HTTP 시험](tests/test_ask.py) · [기업 질문 규격](../docs/API명세서.md#e-같은-질문을-세-가지-상황에서-확인하기)

`backend` 폴더에서 `uv run --frozen pytest -q tests/test_ask.py`로 질문 경로만 시험할 수 있다. [일반 5건 서버](#처음-확인할-때는-임시-데모-서버)는 8000번, [기업 2곳 서버](#관심-기업-조회-api)는 8011번이다. 아래 예시는 기업 서버를 켠 뒤 다른 PowerShell에서 실행한다. Node.js 22 이상을 사용한다.

```powershell
@"
async function ask(question, history = []) {
  const response = await fetch('http://127.0.0.1:8011/ask', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({event_id: 'rule', ticker: 'CHIP', question, history})
  })
  const data = await response.json()
  if (!response.ok) throw new Error(JSON.stringify(data.detail))
  console.log(data.answer_status, data.evidence.length, data.answer)
  return data
}
const question = '이 발표가 이 기업과 어떤 관련이 있어?'
const first = await ask(question)
const history = [{question, answer: first.answer}]
await ask('그럼 더 확인할 점은?', history)
await ask('그럼 수출이 중단됐어?', history)
"@ | node --input-type=module -
```

- 처음 두 질문은 `answered`와 근거 2개, 마지막은 `insufficient_evidence`와 빈 배열을 준다. 두 서버 모두 고정 답변에 `[예시]`를 붙인다. 모델 응답 실패는 503이다. 실사용 DB에서는 모델을 연결하기 전까지 생성이 필요한 경우 503을 반환하며 예시 답변으로 대체하지 않는다.
- 일반 5건 서버에 `event_id`와 `ticker` 없이 “물가와 성장률 소식은?”을 보내면 전체 채팅 형식으로 두 사건 ID가 나온다. `event_id`에 `pce`만 지정하면 물가 발표 원문 한 건을 반환한다. 전체 검색은 제목·요약·지표·사건 ID의 단어 일치와 최근 변경순으로 최대 3건을 사용한다.
- 화면은 전체, 개별 사건, 사건·버전·티커별로 대화를 나눈다. 같은 대화의 최근 문답 6개를 시간순으로 보내고, 질문이나 답변을 편집하지 않는다. 자료에서 찾지 못한 질문도 주제를 잇기 위해 넣는다. 선택이 바뀌면 이전 요청의 응답을 버린다. 정책상 거절과 503은 이력에 추가하지 않는다.
- `create_app(db, answerer=...)`에 동기 함수를 주입할 수 있다. 입력 `AnswerInput`은 질문, 확인된 대화, 현재 원문에 연결된 카드 제목·요약을 담는다. 기업 질문에는 티커, 등록된 한글·영문 기업명, 해당 공시 문단, 연결 이유와 미확인 조건을 추가한다. 함수는 `Draft(answer=..., citations=(1, 2))` 형식으로 한국어 문장과 후보 번호를 돌려준다. 기업 답변은 실제로 쓴 번호만 넣는다. 일반 질문의 번호는 후보 사건 순서다. 자료 부족은 `None`, 생성 장애는 예외로 구분한다. 실제 RNGD 호출은 [실제 질문 생성기](#실제-질문-생성기를-켜는-경우)인 `create_rngd_app`이 `answerer`, `retriever`, `general`을 연결해 처리한다. 정식 품질 평가는 남아 있다.

### 질문마다 자료 찾기

실제 RNGD 서버(`create_rngd_app`)는 질문을 받을 때마다 [자료 검색](app/passages.py)을 거친다. 시연 서버와 `retriever` 없이 만든 서버는 이전처럼 카드 요약과 판정 근거만 쓴다.

- **소식 질문** — 카드를 만든 공식 원문을 900자 안팎의 문단으로 나눈다. 6개 이하면 모두 넣고, 더 길면 질문과 가까운 6개를 찾는다. 긴 원문은 첫 질문 때 색인해 기존 기사용 `*.chroma`에 남긴다. 이 폴더는 서버 프로세스만 쓴다.
- **실시간 답변** — 화면은 `POST /ask/stream`을 쓴다. 답을 쓰는 대로 보내되 최근 네 낱말은 붙잡아 두고, 지금까지의 답이 금액·투자 조언 검사를 통과할 때만 내보낸다. 마지막 줄의 결과만 확정된 답이다.
- **기업과 사건을 함께 질문** — 대표 판정 근거에 사건 시점 공시 최대 5문단을 추가 검색한다. 두 출처를 검증한 자료 답변은 `evidence`에 근거 쌍을 주고 `used_sources`와 `extra_evidence`로 사용한 출처를 구분한다. 일반 지식·대화 기반 답변과 근거 부족은 `basis`를 확인한다. 기업 전체 질문은 `event_ids`와 `extra_evidence`를 사용한다.
- **금액 확인** — 답변의 달러 금액과 퍼센트를 [자료와 대조](app/amounts.py)한다. 자릿수가 다르거나 자료에 없는 숫자면 답변을 보류한다. 문장 뜻까지 검사하지는 않는다.
- **호출 수** — 개별 소식에서 검색어 임베딩을 재사용한다. 긴 원문을 처음 읽을 때는 고유 문단 32개마다 한 번씩 추가 요청할 수 있다. 답을 생성할 예산을 남기고 검색을 줄인다. 질문용 10%는 요청 수 기준이며 실제 문답 수는 검색·생성 경로에 따라 달라진다.
- **전체 소식과 기업 전체** — 제목과 요약을 질문과 의미로 비교해 고른다. 제목과 요약의 벡터는 서버 메모리에만 두므로, 다시 켠 뒤 첫 질문에서 소식 32건마다 임베딩 1회가 더 든다. 자료에 답이 없으면 일반 지식으로 답할지 정하는 생성이 1회 더 든다.
- **기간 검색** — [전체 질문](app/ask.py)은 발행된 최근 200건을 기본으로 삼는다. 특정 기간을 알아보면 기간 주변의 최대 400행을 추가 조회하고 사건 ID로 합친다. 날짜에 맞는 소식을 최대 6건 우선 배치해 최종 8건까지 고른다. 최근 200건 밖의 사건도 검색할 수 있지만 전수 조회는 아니다. [회귀 시험](tests/test_all_chat.py)에서 기간과 과거 기업 소식을 확인한다.

### 기업 질문 시연 범위

[질문 처리](app/ask.py)는 선택한 사건과 공시를 먼저 확인한다. 아래는 NVDA 수출 통제 카드에서 확인할 수 있는 예다.

| 질문 | 시연 결과 |
|---|---|
| 이 발표가 엔비디아와 어떤 관련이 있어? | 연결 이유와 미확인 조건을 설명하고 카드와 같은 출처 두 개를 보여 준다. |
| 그럼 더 확인할 점은? | 같은 범위에서 성공한 문답을 함께 보내면 미확인 조건을 돌려준다. |
| 이 발표와 여행업은 어떤 관련이 있어? | 근거 부족으로 보류한다. 반도체 설명을 반복하지 않는다. |
| 공매도 제도와 어떤 관련이 있어? | 이 카드의 시연 범위를 벗어나 보류한다. 별도 공매도 제도 기사의 요약은 가능하다. |
| 공매도할까? 또는 주가 전망 알려줘 | 매매 추천과 주가 예측을 제공하지 않는다고 안내한다. |

기업 시연은 질문 전체가 정해진 문형과 맞아야 한다. 회사는 선택한 티커·등록명 또는 ‘이 기업’ 같은 표현으로 지칭할 수 있다. ‘성장률 발표’처럼 주제를 붙인 경우 제목에 같은 단어가 있어야 한다. 표현이 낯설면 관련 질문도 보류할 수 있다. 일반 뉴스 검색과 개별 기사 요약 방식은 유지한다.

별도로 연결한 생성기는 시연 문형에 묶이지 않는다. 일반·개별·기업 질문 모두 요청 전과 생성 후에 같은 매매 표현 검사를 거친다. ‘공매도 제도’ 같은 중립 표현을 제외한 뒤 나머지 문장에서 매매 요청을 다시 찾는다. 제한된 생성문은 출처 없이 근거 부족으로 처리한다. [회귀 시험](tests/test_question_scope.py)은 대표 표현을 검증한다. 규칙으로 모든 표현의 의미나 생성문과 출처의 일치까지 판별할 수는 없다.

### 경제 기사 제목과 답변 표기

일반·사건·기업 질문의 답변과 기업 관련성 판정 문장은 [같은 문장 검사](app/matches.py)를 사용한다. 예시 답변에 제목과 요약을 붙여도 `미국 금리: 동결`, `투자액은 $100입니다.`, `달러/원 : 1,420원`을 표시할 수 있다. 저장한 기사 원문과 출처 URL은 수정하지 않는다.

| 표기 | 허용 예시와 범위 |
|---|---|
| 금액 | 숫자 앞의 `$`, `€`, `£`, `¥`, `₩`. `-$1,234.50`, `€ 20.09`처럼 부호와 소수점을 유지한다. |
| 등락과 시각 | `+0.2%`, `−0.1%p`, `08:30`. 한국어 제목·닫는 괄호·퍼센트·숫자 뒤와 CPI, PPI, PCE, GDP, EPS, FOMC, PMI, ETF, USD, KRW 표제에 콜론을 쓸 수 있다. |
| 지수와 환율 | `S&P 500`, `원/달러`, `달러/원`, `USD/KRW`. 임의의 경로나 기호 조합은 허용하지 않는다. |

문자 폭 등은 기존 NFKC 규칙으로 정규화한다. 예를 들어 `＄３００`은 `$300`으로 표시된다. 기호를 검사할 때만 허용 문맥을 표시하고 원래 숫자와 단위를 그대로 반환한다. 환산이나 수치 검산은 수행하지 않는다. 링크·태그·출처 식별자는 본문에 직접 넣지 않는다. 출처는 서버가 만든 별도 필드로 전달한다.

[경제 문장 시험](tests/test_economic_text.py)은 `backend`에서 `python -m pytest -q tests/test_economic_text.py`로 실행할 수 있다. 실제 NPU 호출이 필요 없다.

### 목록과 새 소식 확인

서버를 실행한 뒤 [일반 목록](http://127.0.0.1:8000/events)을 열면 새 소식 2건과 지난 소식 3건이 보인다. 주요 소식 3건은 앞의 5건과 겹친다. [API 문서](http://127.0.0.1:8000/docs)의 `GET /events/new`에 목록 응답의 `checked_at`을 `since`로 붙여 넣는다. 중간에 새로 발행된 카드가 없으면 `events`는 빈 배열이다.

다음 예시는 같은 서버 주소에서 또는 Node.js 22 이상에서 실행한다. 별도 모듈 파일로 실행할 때는 `.mjs`를 사용한다. 임시 데모에서 첫 줄은 `2 3 3 0`이다.

```js
const base = "http://127.0.0.1:8000"
const first = await fetch(base + "/events")
if (!first.ok) throw new Error(String(first.status))
const feed = await first.json()
const params = new URLSearchParams({ since: feed.checked_at })
const next = await fetch(base + "/events/new?" + params)
if (!next.ok) throw new Error(String(next.status))
const changes = await next.json()
console.log(feed.fresh.length, feed.past.length, feed.major.length, changes.events.length)
console.log(feed.checked_at, changes.checked_at)
```

- 폴링은 화면이 열려 있을 때 1분마다 호출하는 방식이다. 서버에 연결한 화면은 이 방식으로 자동 조회한다. 직전 요청이 끝나기 전에는 다음 요청을 겹치지 않는다.
- `checked_at` 문자열은 시간대와 소수점 아래 자릿수까지 그대로 전달한다. `new Date()`를 거쳐 밀리초로 줄이면 경계의 카드를 다시 받을 수 있다. `URLSearchParams`가 시간대의 `+`를 `%2B`로 인코딩한다.
- 성공한 응답의 카드를 ID별로 반영한 뒤 그 응답의 `checked_at`으로 다음 기준을 바꾼다. 결과가 비어 있어도 성공했으면 갱신한다. 연결 실패 때는 이전 값을 유지한다. 잘못된 시각으로 422가 오면 목록을 다시 받아 기준을 복구한다.
- 같은 과거 기준으로 재요청하면 이미 받은 카드가 다시 올 수 있다. 다음 기준으로 이어서 조회할 때 중복되지 않는다. 상세 규칙과 오류 응답은 [API 명세](../docs/API명세서.md)에 있다.

### 실사용 DB로 실행할 때

데모 서버를 먼저 종료하고 아래 명령을 사용한다. 서버 시작 시 `data/news.sqlite3`가 없으면 빈 v4를 만들고, 기존 v1~v3는 자동 전환하지 않는다. 초기 데이터가 없으면 상태 확인은 200이고 사건 조회는 404다. 다른 모드나 알 수 없는 스키마는 시작 시 거절한다.

```powershell
uv run --frozen uvicorn app.main:app --host 127.0.0.1 --port 8000
```

`GET /health`는 일반 뉴스용 테이블과 서비스 상태를 읽는 간단한 점검이다. 조회 기준 시각을 변경하지 않는다. 공시 검색 준비 상태는 `create_app(filing_probe=...)`에 전달한 로컬 상태 함수로 분리해서 확인한다. 단건 조회는 이 함수를 호출하지 않는다. 목록과 새 소식 요청은 DB에 저장된 카드를 읽는다. 자동 수집, 모델 추론, 브라우저 알림은 서버를 켜도 시작되지 않는다.

### 재현 시험

```powershell
uv run --frozen pytest -q tests/test_api.py
uv run --frozen pytest -q
uv run --frozen ruff check app tests
```

## 카드 목록을 확인하는 가장 빠른 방법

```powershell
uv run python -c "from app.db import Database,DEMO; d=Database(DEMO,demo=True); print([e['title_ko'] for e in d.load_lists()['fresh']])"
```

## 수집 담당 → AI 담당 → 화면 담당

1. 수집 담당은 출처 이용 조건과 AI 허용 여부를 먼저 확인한다. source(name, kind, feed_url, interval_min)으로 출처를 등록한다. 같은 URL의 이름이나 종류를 바꾸면 오류가 난다. save_batch(source_id, items, cursor)는 새 글과 마지막 처리 위치를 함께 저장한다. 제목이나 시각이 없거나 주소가 잘못된 글이 하나라도 있으면 묶음 전체를 저장하지 않으므로 먼저 걸러낸다. 실패하면 source_error(source_id, code)로 오류를 남긴다. 수집기가 사용할 커서는 sources.cursor_value다. 같은 URL의 제목·본문 해시가 달라졌으면 반환값 changed에 담기므로 수집기가 별도 기록한다. 자동 정정과 원문 덮어쓰기는 하지 않는다.
2. 기본 호출 `claim_next()`는 발표 시각이 지난 글과 정각에 도달한 글 중 처리 가능한 한 건을 오래된 순으로 선점한다. 서비스에서는 [기업 우선 순번](#65-뉴스-자동-처리-작업자)도 사용한다. 지금 처리할 글이 없으면 `None`이다. 기본 300초 안에 처리하고 모델 호출 중 DB 잠금을 유지하지 않는다. 신규·중복·후속 판정, 수치·내용 검증은 AI 파이프라인에서 먼저 수행한다. 아래 예시는 네트워크나 모델을 부르지 않는다.
3. 서버는 GET /events에 load_lists(), GET /events/new에 changes_since(since), GET /events/{id}에 load_event(id)를 연결했다. 조회 결과는 일반 dict다. 단건 None은 404로 변환한다. POST /ask는 카드 버전의 기사와 원문을 대조한다. 기업 질문은 read_verified_match로 공시까지 검사한다. 시간은 시간대가 필요하며 내부 UTC, 응답 한국 시간이다. since는 서버가 준 checked_at을 그대로 URL 인코딩한다. 새 알림은 카드가 공개된 시점을 기준으로 하며 24시간이 지난 카드는 알림에서 빠진다.

### 발표 시각과 작업 대기

- 예를 들어 09시 발표 자료를 08시 58분에 받으면 원문과 발표 시각을 저장한다. 발표 전에는 `pending`으로 남고 시도 횟수는 0이다. 다른 기사는 계속 처리할 수 있다.
- 09시부터 작업자가 가져갈 수 있다. API만 켜면 수집 작업자가 없고, 통합 실행은 작업자를 함께 켠다. 작업자가 `claim_next()`를 다시 호출하고 분석 결과를 `apply_result()`로 저장해야 한다. 늦게 끝나도 발표 후 24시간 이내라면 카드 발행 시점에 알림 대상이 된다.
- 이전 버전으로 미리 만든 카드도 발표 전에는 일반·기업 목록과 질문에서 제외한다. 이전에 발행한 카드의 후속 자료는 해당 자료가 발표될 때까지 링크를 숨긴다. [알림 기준](../docs/API명세서.md#기준-시각과-재시도)과 [검증 사례](tests/test_publication.py)를 함께 확인한다.

### 실행 가능한 예시

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from app.db import Database

with TemporaryDirectory() as folder:
    db = Database(Path(folder) / "example.sqlite3")
    source = db.source("가상 기관", "official", "https://example.org/feed", 1)
    db.save_batch(source, [{
        "url": "https://example.org/gdp",
        "publisher": "가상 기관", "title": "GDP report",
        "published_at": "2026-12-23T13:30:00Z",
        "body": "Quarterly GDP growth was 4.3 percent annualized."
    }], cursor="batch-1")
    job = db.claim_next()
    result = db.apply_result(job["article_id"], job["tries"], {
        "action": "create", "relation": "신규", "target_event_id": None,
        "evidence_article_ids": [job["article_id"]],
        "card": {
            "title_ko": "GDP 발표", "summary_ko": "연율 4.3% 성장했어요.",
            "key_label": "연율", "key_value": "4.3%", "indicator": "GDP",
            "why_ko": "경기 흐름을 보여줘요.", "good_ko": "경제 규모가 늘었어요.",
            "worry_ko": "앞으로의 성장률은 알 수 없어요.",
            "importance": 4, "importance_reason": "전체 경제 지표"
        }
    })
    print(db.load_event(result["event_id"]))
```

- 글의 body는 허용된 공식 전문만 받는다. 언론 기사 본문은 반드시 None으로 둔다. title_ko, origin_key(인용 계통), title_key(제목 묶음), priority(관련 뉴스 정렬 우선순위)는 수집·분석 담당이 제공할 수 있다. 제목 유사도는 후보 정렬에만 쓴다. 취재 독립성은 별도로 확인한다.
- create는 새 ID를 발급한다. 나머지 작업은 target_event_id가 필요하다. attach는 중복 또는 짧은 공식 후속의 링크만 붙여 카드와 알림 시각을 보존한다. update는 공식 후속 전용이며 본문이 600자 미만이거나 지금 카드보다 먼저 나온 발표면 attach로 바뀐다. 언론 기사로만 만든 카드면 길이와 시각에 상관없이 promote로 바뀌므로 card를 항상 함께 준다. promote는 언론 기사로 만든 카드를 최초 공식 자료로 다시 쓰는 경우에만 쓴다. 공식 원문 안내는 change_ko(예: 3차 발표, 없으면 발표), 번역 기사 제목은 decision의 title_ko, 카드 비교표는 card.compare에 전달한다.
- 정상 저장은 같은 트랜잭션에서 원문 연결, 점수, 카드와 이력을 반영한다. 입력 검증이 실패하면 저장을 롤백하고 해당 글은 작업자가 계속 소유한다. 작업자는 mark_failure(article_id, tries, error_code, retry_at)로 재시도 시각을 지정한다. 생략하거나 세 번째 선점이면 failed로 끝난다. 다른 작업자가 이어받았거나 기한이 지났을 때, 또는 저장 시점이 발표 전으로 돌아갔을 때 `StaleWork`가 발생한다. 기존 결과를 버린다. 선점 기한이 남아 있으면 만료 후에 다시 가져갈 수 있다.
- rules.py는 PRD의 초기값을 사용한다. 공식 링크 존재와 기사 수는 사실 여부를 보증하지 않는다. 확인한 상충 사례는 review(event_id,"conflict",reason,0.2)로 표시한다. clear_review로 명시적으로 해제한다. 주기적으로 refresh_scores()를 호출해 시간 경과에 따른 화제성을 갱신한다. 시연 DB에서는 점수를 바꾸지 않는다. 대표 점수·충돌 상태의 상세 이유는 내부 전용이다.
- reserve_call(scope,start,end,limit,request)는 공통 키의 한도 구간 [start,end)에서 전송 전에 슬롯을 확보한다. request에 model, task, 선택 article_id를 준다. 반환값이 None이면 호출 보류, 그 외에는 finish_call(request_id,"ok",elapsed_ms) 등으로 마친다. 실패와 재시도도 한도에 포함한다. 서로 다른 DB나 별도 도구의 호출까지 집계하지 않는다.

## 1.3 사건 후보 찾기와 버전 확인

[흐름도](../docs/로직흐름도.md) · [고정 판정 시험](tests/test_candidates.py) · [개발 기록](../docs/개발기록.md#작업-13-검증)

같은 분기의 GDP를 여러 매체가 보도해도 카드 한 장을 유지한다. 공식 수정 발표가 오면 같은 사건 ID로 새 버전을 발행한다. 다른 분기의 GDP는 별도 사건이다. 이 단계에서는 **비교할 후보를 찾는 일**과 **실제로 같은 사건인지 결정하는 일**을 분리한다.

1. `claim_next()`로 받은 제목과 확인한 메타데이터를 `db.find_candidates(job["title"], country="US", institution="BEA", indicator="GDP", period_key="2026-Q3")`에 전달한다. 새 카드를 만들 때도 같은 키를 `decision["card"]`에 둔다. 기간은 기사 작성일이 아니라 발표 대상 기간이다. 입력에서 알 수 없는 항목은 생략한다. 이 함수가 원문에서 기관이나 분기를 자동 추출하지는 않는다.
2. 양쪽의 국가·기관·지표·대상 기간 중 알려진 값이 하나라도 충돌하면 제외한다. 발표 차수 `release_stage`는 바뀔 수 있다. 검색 우선순위는 기관·지표·기간 일치 → 지표·기간 일치 → 지표·기관 일치 → 제목만 일치 순이다. 같은 순위에서는 제목 점수, 최근 발표 시각, 사건 ID 순으로 최대 5건을 반환한다.
3. 제목은 현재 카드와 연결된 처리 완료 기사의 원제·한국어 제목을 비교한다. 대소문자·전각·공백을 정리하고 단어열이 같으면 1점, 문자가 포함된 공통 단어가 두 개 이상이면 교집합 크기를 합집합 크기로 나눈다. 소수는 한 덩어리로 읽고 숫자만 있는 값은 두 단어 기준에서 뺀다. 각 제목의 점수 중 가장 높은 값을 쓴다. `topic_rank`와 `title_rank`는 검색 순서용이며 신뢰도나 동일 사건 판정값이 아니다. 제목에만 기간이 적혀 있다면 분기 구분을 보장하지 못한다.
4. 실제 연동에서는 서버가 보관한 후보 목록을 `db.apply_result(job["article_id"], job["tries"], decision, candidates=matches)`에 넘긴다. 모델이 돌려준 목록으로 바꾸지 않는다. 기존 사건을 지정할 때 후보 밖의 ID는 거절한다. 조회 후 버전이 바뀌면 `StaleCandidate`가 발생한다. 작업 소유권이 유효한지 확인하고 새 후보로 다시 판정한다. 기존 호출과의 호환을 위해 `candidates`를 생략하면 목록·버전 대조는 하지 않는다. 빈 목록 `[]`을 전달하면 기존 사건 연결은 허용하지 않는다.
5. `create`는 버전 1로 시작한다. `attach`는 새 기사를 연결하고 점수만 갱신한다. `update`와 `promote`는 각각 새 버전을 하나 추가한다. 신규 판정을 내리는 주체는 호출자다. 후보가 있다는 이유만으로 자동 병합하지 않는다. 이번 시험은 고정 판정만 사용했다.

아래 예시는 `backend`에서 실행한다. 임시 데모 DB에서 메타데이터가 없는 기존 카드도 제목으로 찾는다.

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from app.seed_demo import seed

with TemporaryDirectory() as folder:
    db = seed(Path(folder) / "demo.sqlite3", "2026-12-26T07:00:00+09:00")
    title = db.load_event("gdp", "2026-12-26T07:00:00+09:00")["title_ko"]
    matches = db.find_candidates(title)
    assert [row["event_id"] for row in matches] == ["gdp"]
    print([(row["event_id"], row["revision"]) for row in matches])
```

현재는 SQLite와 파이썬 표준 라이브러리로 조회한다. 기존 기사 벡터 실험 모듈을 호출하지 않는다. 대량 누적 시 제목 비교 비용과 실제 사건 30건의 판별 정확도는 아직 측정하지 않았다.

## 6.5-A 서비스 호출 예산

동일 PC의 서비스 작업자와 질문 API에 같은 SQLite 경로, `RNGD_QUOTA_SCOPE`, `RNGD_DAILY_LIMIT`, `RNGD_RESET_UTC`를 사용한다. 다른 PC와는 동기화되지 않는다. 여러 PC가 같은 프로젝트를 쓰면 각 PC의 일일 한도를 팀에서 배정한 양으로 낮춘다. 기본 10,000회와 UTC 15시 경계는 프로그램 설정이다.

- [예산 계산](app/budgets.py)은 서비스 최초 구축·정정·복구 20%, 자동 분석·판정 재시도 60%, 질문 10%를 내림하고 나머지는 예비분으로 남긴다. 미완료·실패·재전송도 한 번씩 차감한다. `model_calls.task`에는 서비스 용도별로 `setup:`, `auto:`, `ask:`가 붙는다. 과거 실험 도구의 미분류 요청에는 총량 한도만 적용하므로 실험과 서비스 동시 사용에 유의한다.
- `worker.json`의 주기별 `budget`에서 UTC 초기화 시각, 일일 배정, 각 용도의 남은 여유, 별도 실행 잔량을 확인한다. 용도별 잔량을 더하면 기존 미분류 지출 때문에 실제 가용량보다 클 수 있다. 기업 10곳의 새 기사 시작에는 자동 분석 잔량과 실행 잔량 모두 최소 21회가 필요하다.
- 일일 분석 여유가 부족하면 기사를 선점하지 않는다. 도중에 장부가 거절한 기업 판정은 대기열에 둔다. 작업자가 계속 실행 중이면 다음 기간 첫 주기부터 다시 처리한다. 실패한 질문은 자동으로 다시 전송하지 않는다. 일일 한도와 독립된 `--budget`으로 프로세스 자체가 종료되면 작업자를 다시 실행해야 한다.
- [검증 결과](../docs/검증결과.md#65-a)의 재검산은 같은 실험 PC에서 `uv run --frozen python ../docs/audit65a.py`로 한다. 키와 추가 전송은 필요 없다. 원본 기사·벡터·실험 장부는 Git에 포함되지 않는다. `app.budget_trial --live`는 6.5 고정 표본으로 새 실험을 만드는 명령이며 실행할 때마다 최대 41회가 청구될 수 있다. `app.budget_probe --check`는 해당 날짜의 최초 실험 자료에 대한 오프라인 검사다. 별도 진단 5회는 이미 수행했다.

## 6.5 뉴스 자동 처리 작업자

[검증 기준과 실측](../docs/검증결과.md#65-수집부터-기업별-카드까지) · [예약 실행](app/news_loop.py) · [시험](tests/test_news_loop.py) · [독립 검산](../docs/audit65.py)

### 서비스 DB로 실행

`backend`에서 [공시와 색인 준비](#63-실제-기업-10개-공시-준비)를 먼저 마친다. 처음이라면 `uv run --frozen python -m app.annual_setup --run --service`에 SEC 연락처와 RNGD 키가 필요하다. 최초 구축에는 별도 모델 요청이 발생한다. 이미 구축했다면 반복하지 않는다.

```powershell
uv run --frozen python -m app.news_loop --service --sync --budget 200
```

- SEC 연락처는 저장된 값을 쓰고, 없으면 입력받는다. RNGD 키는 서버 설정을 사용한다. `--sync`를 생략하면 연차공시 동기화를 생략한다. 8-K 수집은 기업 등록 상태와 연락처, SEC 대기 조건을 별도로 확인한다. 실행 시점과 이후 6시간마다 색인을 검사한다. 서비스에서는 점검당 최대 20회로 손상 문단을 복구하고, `--sync`를 쓰면 같은 주기에 공시 추적도 먼저 실행한다. 개별 작업자 명령은 초기 공시 생성이나 웹 서버 실행을 담당하지 않는다. 통합 실행은 일일 예산 모드로 작업자를 시작한다.
- 연준·노동부·에너지정보청·백악관 발표와 백악관 팩트시트를 조회한다. 보통 한 묶음을 마친 뒤 60초 기다린다. 서비스 모드에서 묶음을 모두 처리하고 즉시 처리할 기사가 남으면 다음 묶음을 바로 시작한다. 저장 기사만 처리하는 동안에는 다음 조회 시각까지 피드를 다시 요청하지 않는다. 출처별 실제 조회 간격은 기본 15분, 팩트시트는 60분 이상이다. 오류 시 해당 출처의 대기 시간을 지킨다. 서비스 모드는 피드 응답을 최대 3초 기다린 뒤 이미 수집한 기사를 처리한다. 이후에도 수집 중인 출처는 중복 요청하지 않는다.
- 매 주기 먼저 판정이 누락됐거나 공시가 준비된 사건 한 판을 확인하고, 기본 기사 4건을 처리한다. `--jobs 2 --rounds 2`를 붙이면 두 주기 동안 주기당 최대 두 기사다. 네 번 중 앞 세 번은 등록 기업 영문명이 들어간 최신 기사, 없으면 최신 기사부터, 네 번째는 가장 오래 기다린 발행 가능 기사부터 읽는다. 순번은 실행을 새로 시작하면 처음부터 센다. 이름은 우선순위의 단서이며 실제 판정에는 사건 당시의 공시와 기사 근거가 필요하다.
- 현재 카드 생성 프롬프트는 `news-card-v5`다. 기업을 판정할 때 같은 판의 공식 기사에서 등록 영문명이 처음 등장한 행의 앞뒤 부분을 최대 800자까지 함께 보낸다. URL·메일로 보이는 표현이 있으면 그 발췌를 생략한다. 별칭만 있는 자료는 놓칠 수 있다. 명단 등 단순 언급만으로 직접 관련으로 표시하지 않도록 모델에 요구한다.
- 작업자는 등록 기업 전체를 분석한다. API는 전달받은 티커만 반환하고 React는 전체 등록 티커로 조회한 뒤 관심 기업 화면에서 선택을 적용한다. 브라우저를 닫아도 작업자는 계속된다. DB당 작업자는 하나다. 별도 구축·동기화·복구 전에 작업자를 종료한다. 잠금 파일은 임의로 지우지 않는다.
- `--budget`은 이 실행에서 허용한 전송 시도 수다. 분석 외 공시 반영·복구와 형식 보정도 포함한다. 기사 하나의 보수적 상한은 분류 2회, 비교와 카드 생성 각 2회씩 최대 두 차례, 공유 임베딩 1회, 기업당 판정 1회다. 등록 기업 10곳과 공식 출처만 있으면 21회 여유가 필요하다. 별도 `news` 출처와 제목 분류기가 활성화되면 1회를 더 잡는다. 실행 한도가 이보다 적게 남으면 종료한다. DB의 일일 한도가 부족하면 새 기사 선점을 미루며 실제 전송 직전에도 다시 예약한다. 여러 PC가 다른 SQLite 장부로 같은 키를 쓰는 상황은 합산하지 못한다.
- 최근 100주기는 `data/worker.json`, 지속 상태는 `data/news.sqlite3`에 남는다. `collecting`은 진행 중, `waiting`은 재조회 시각 전이다. `budget`은 호출 여유 부족이다. 주기 로그의 `poll`은 피드 수집기 호출 여부이며 false면 이미 저장된 기사만 처리한 주기다. `calls`는 뉴스 분석, `requests`는 유지보수까지 합친 이번 실행 전체의 예약 ID다.
- 저장 전 중단된 기사는 5분 임대가 끝나면 다시 선점할 수 있다. 기사당 최대 3회이며 이미 전송된 요청의 비용까지 되돌릴 수는 없다. 저장 후 중단된 기업 판정은 다음 주기에 복구한다. 검색 실패는 일반 카드를 유지한 채 실패로 남는다. 실패 목록에서 현재 판의 `match_id`를 확인하고 작업자를 멈춘 다음 `uv run --frozen python -m app.news_loop --service --retry 123`처럼 실제 번호를 넣는다. 자동 반복은 없고, 이 명령은 해당 기업 판정만 최대 2회 호출한다.

### 6.5-B 집중 유입과 질문 시험

backend에서 `uv run --frozen python -m app.burst_trial`로 전체를 재현한다. 한 규모만 확인하려면 `--size 10`처럼 지정한다. [재생 도구](app/burst_trial.py)는 외부 네트워크와 프로젝트 키 없이 임시 DB로만 동작한다. 서비스 DB를 만들거나 실제 웹 화면에 자료를 공급하지 않는다. 결과는 `data/check65b/<UTC>/report.json`에 새로 저장한다. incomplete는 검사 중단, review는 지연 기준 미달, passed는 지정한 규모의 로컬 검사 통과다.

- 같은 합성 입력으로 질문 없는 실행과 질문 두 세션을 비교한다. [판정 기준 및 수치](../docs/검증결과.md#65-b)와 [회귀 검사](tests/test_burst_trial.py)를 함께 확인한다.
- 시험에 쓰는 2,000회는 모의 전송 상한이다. 서비스 기본 상한 200회로는 10개 기업과 신규 100건을 한 번에 처리할 수 없다. 종료 뒤 남은 기사는 SQLite에서 다음 실행을 기다린다. 실서비스 호출량은 별도로 관리한다.

### 두 주기 실험

6.3 실험 DB와 공시 파일, Chroma 색인이 준비된 PC에서 원본 쓰기를 멈추고 실행한다.

```powershell
uv run --frozen python -m app.news_loop --live
```

매 실행마다 `data/check65/<실행시각>/`에 복사본을 만든다. 빈 뉴스 목록에서 시작해 공식 피드 5개를 요청하고 MSFT·NVDA·AMZN 기준으로 2건씩 2주기를 실행한다. 출처별 조회 간격은 그대로 지키고 첫 수집 완료를 기다린다. 실험은 색인을 검사만 한다. NPU 전송은 최대 56회이며 서비스 DB에는 사용량만 기록한다. 실제 입력이 관련 카드를 만들지 못하면 미통과로 남긴다.

종료 뒤 `uv run --frozen python ../docs/audit65.py data/check65/<실행시각>`으로 검산한다. 꺾쇠 부분은 방금 만들어진 폴더명으로 교체한다. 검산에는 네트워크와 키가 필요 없다. 카드 내용이 원문과 맞는지는 사람이 따로 읽는다.

### 기업 판정 보완과 고정 자료 재검증

정기 작업자와 `--retry`는 판정 11판을 사용한다. 고정 기사 4건과 기업 10곳으로 [11판 실제 응답](../docs/검증결과.md#65-a1)을 확인했다. 뉴스 카드 생성은 v5(`news-card-v5`)이고, 저장된 v4 이하 카드도 계속 읽는다. 과거 비교 도구와 단독 `NewsWorker`의 기본 판정은 7판이다. 단독 작업자에서 현재 서비스와 같은 경로가 필요하면 `match_version=app.quality.VERSION`을 명시한다. 기존 카드와 저장된 판정을 자동으로 일괄 변경하지 않는다.

- 기업명·티커·등록 별칭이 뉴스에 없는 경우 직접 판정을 금지한다. 단순 제품명은 직접 행동의 근거가 되지 않는다. 이름이 있어도 단순 참석이나 언급은 직접 판정하지 않도록 모델에 요구한다.
- 간접은 구체적 연결 경로와 뉴스 및 대표 공시의 실제 구절을 요구한다. 원문 입력과 첫 번째로 인용한 문단에서 각각 확인할 수 없거나 일반 주제만 제시하면 보류한다. 서로 다른 언어의 두 구절이 뜻까지 일치하는지는 별도의 평가가 필요하다.
- 검증 오류는 필드 누락, null, 잘못된 자료형, 빈 문자열, 한글 없음, 줄바꿈, 참조·링크, 길이, 기타 형식으로 구분한다. 거절한 응답 그대로를 작업 로그에 저장하지 않는다. `held`와 `failed`는 별도 상태로 유지한다.

[6.5 보완 결과](../docs/검증결과.md#65-보완-판정-비교) 재현에는 실험 PC의 로컬 자료가 필요하다. `backend`에서 실행한다. 실험 모드는 원본을 보존하고 `data/check65/rechecks/`에 새 사본을 만든다. 저장된 서버 키를 사용한다.

| 호출 방법 | 선행 자료와 범위 |
|---|---|
| `uv run --frozen python -m app.recheck65 --live` | 원본 `data/check65/20261227T045845793649Z` 및 해당 공시·색인 필요. 실패 3건만 복구하는 사본과 전체 비교 사본이 별개다. 현재는 7판과 9판을 비교한다. 합성 대조 포함 최대 33회 |
| `uv run --frozen python -m app.recheck65 --replay` | 위 원본과 보관한 8판 보고서 `20261227T051224054833Z` 필요. 저장한 후보 ID와 순서를 확인한 뒤 9판을 재실행한다. 최대 12회 |
| `uv run --frozen python ../docs/audit65plus.py data/check65/rechecks/20261227T051538688555Z` | 당시 세 실행 사본과 공용 장부를 대조한다. 네트워크와 키를 사용하지 않는다 |

이 명령은 특정 실험을 복원하는 용도다. 다른 PC의 새 설치에는 원본 사본이 없으므로 일반 서비스는 앞 절의 `--service` 경로로 실행한다.

## 6.4-A 공시 준비 후 기업 판정 재개

[결과](../docs/검증결과.md#64-a-기업-판정-재개) · [작업자](app/pipeline.py) · [판정 대기 처리](app/match_ready.py) · [시험](tests/test_match_ready.py)

일반 카드를 먼저 저장하고 기업별 판정 행을 `pending`으로 만든다. 공시와 색인이 준비된 기업만 모델을 호출한다. 뉴스가 나온 시각을 기준으로 공시 판을 고른다. 나중에 수집한 공시라도 그때 이미 공개된 원문이어야 한다. 서버는 새 판의 공시가 준비되기 전까지 만료된 이전 판으로 답하지 않는다.

| 확인 결과 | 의미 | 작업자가 하는 일 |
|---|---|---|
| `missing_filing` | 회사에 등록된 공시 없음 | 등록 대기 |
| `future_only` | 뉴스보다 늦은 공시만 있음 | 사건 당시 유효했던 이전 공시 대기 |
| `tracking_pending` | 공시 추적기가 유효한 판을 확정하지 못함 | 정정 범위와 색인 완료 확인 대기 |
| `index_unavailable`, `index_incomplete` | 검색기 미연결, 자료·색인 불완전 | 같은 DB의 검색기를 연결하고 [점검·복구](#64-공시-색인-점검과-복구) 후 재확인 |
| `invalid_source_or_time` | 원문 연결 또는 공개 시각 오류 | 현재 시각으로 대체하지 않고 확인 대기 |
| `ready` | 준비된 대기 건 | 처리 시점에 다시 확인 후 판정 |

`worker`는 같은 SQLite와 공시 전용 색인을 사용하는 `NewsWorker`다. 작업자는 한 DB에 한 프로세스로 운영한다.

```python
waiting = worker.waiting()  # (사건 ID, 판, 기업 ID)별 현재 사유 조회. 모델 호출 없음
result = worker.filings_ready("nvda")  # 해당 기업 중 준비된 사건 한 판만
# 또는 유휴 시 worker.resume_one()으로 누락된 조합부터 한 판씩 확인한다.
```

- 완료 알림이 없어도 `run_once()`에 처리할 기사가 없으면 대기열을 확인한다. 한 번에 한 사건 판까지 처리한다. 지금 실행 가능한 건이 없으면 `None`이다. 판정 사유는 매번 실제 자료로 계산하며 별도 DB 열을 만들지 않는다.
- 기존 `held`와 `failed`를 자동으로 다시 보내지 않는다. 근거 부족과 일시 오류는 자료 준비와 따로 관리한다. 기존 실패 건은 [실패한 기업 판정 복구](#실패한-기업-판정-복구)에서 확인한다.
- 이 코드는 주기 실행 서버를 띄우지 않는다. 작업자를 호출하는 쪽에서 공시 준비 후 또는 유휴 시간에 실행한다. [6.5 예약 실행](#65-뉴스-자동-처리-작업자)이 매 주기 먼저 이 경로를 확인한다. 전송 뒤 저장 전 강제 종료되면 해당 요청은 재전송될 수 있다.

### 격리 실험

6.3의 실험 자료가 있는 PC에서 원본 색인 쓰기를 멈춘 뒤 `backend`에서 실행한다. 실행마다 `data/check63/ready-trials/` 아래에 사본을 만든다. 뉴스는 시험용이며 실제 엔비디아 공시를 사용한다.

- `uv run --frozen python -m app.readiness_trial --offline`으로 모의 응답과 실제 색인 사본을 시험한다.
- `uv run --frozen python -m app.readiness_trial --live`는 설정된 키로 Qwen3와 Gemma를 각각 최대 1회 호출한다. 공용 장부에 사용량을 기록한다.
- `uv run --frozen python ../docs/audit64a.py <실험폴더>`로 실호출 장부, 재개방, 추가 호출 차단과 FastAPI 인용을 대조한다. 장부 시간대가 겹치지 않도록 다른 모델 실험은 함께 돌리지 않는다.

## 언론 기사 앞단 분류기

언론 기사 제목 중 확실히 사건이 아닌 것을 Gemma보다 먼저 가려낸다. [prefilter.py](app/prefilter.py)가 Qwen3-Embedding-8B 벡터에 학습된 가중치 4,096개([prefilter.json](app/prefilter.json))를 곱해 판단한다. 연준·부처·백악관 발표와 기업 공시는 거치지 않는다. 현재 정기 수집에는 언론 기사(`news`) 출처가 없어 이 분류기는 호출되지 않는다. 언론 기사를 기사 대기열에 넣을 때 적용된다.

| `NEWS_PREFILTER` | 동작 |
|---|---|
| `record` (기본) | 판단만 기록하고 모든 기사를 지금처럼 Gemma가 분류한다. 임베딩 호출이 조금 늘어난다 |
| `filter` | 버릴 글을 Gemma에게 묻지 않고 제외한다. 20개 중 1개는 점검용으로 그대로 보낸다 |
| `off` | 임베딩도 부르지 않는다 |

- 대기 중인 제목을 최대 16개씩 묶어 임베딩 한 번으로 처리한다. 임베딩이 실패하거나 설정한 임베딩 모델이 다르면 Gemma가 전부 판단한다.
- 판단은 `data/worker.json`의 `processed[].prefilter`에 남는다. `drop`이 true인데 `model_kept`도 true면 분류기가 잘못 버릴 뻔한 기사다. DB와 API 형식은 그대로다.
- [홈페이지의 세 매체](app/rss_service.py)는 별도 RSS 목록으로 제공하고 `news.sqlite3`의 기사 대기열에 넣지 않는다. 이 경로에는 사전 분류기와 외부 모델을 적용하지 않는다. [RNGD 실험](https://github.com/KunHeeLee7/rngd-inference-lab) 성능은 운영 화면이나 기업 관련성의 정확도가 아니다.
- 다시 학습할 때는 `uv run --with scikit-learn python -m app.prefilter_train 정답.csv`를 쓴다. 기사 제목이 든 CSV는 저장소에 올리지 않는다.

## 6.4 공시 색인 점검과 복구

[판정 기준과 실측](../docs/검증결과.md#64-색인-복구와-재개) · [복구 명령](app/index_repair.py) · [색인](app/filing_index.py) · [회귀 검사](tests/test_index_repair.py)

**등록된 공시의 색인만 점검한다.** 먼저 6.3에서 같은 대상 DB에 공시와 문단 파일을 준비한다. 일반 피드 조회에는 색인이 필요하지 않다. 같은 경로에서 공시 추적기·색인 구축·복구 작업을 동시에 실행하지 않는다. 아래 명령은 `backend`에서 실행한다.

| 목적 | 명령 |
|---|---|
| 실험 DB의 남은 문단과 예상 요청 상한 확인 | `uv run --frozen python -m app.index_repair --plan` |
| 실험 DB의 복구 요청을 최대 2회까지 허용 | `uv run --frozen python -m app.index_repair --repair --budget 2` |
| 서비스 DB 점검 | `uv run --frozen python -m app.index_repair --plan --service` |
| 서비스 DB 복구 또는 재개 | `uv run --frozen python -m app.index_repair --repair --service --budget 20` |

- **먼저 확인** · `--plan`은 모델을 호출하지 않는다. Chroma 경로가 비어 있으면 빈 색인이 생성될 수 있다. 보고서에는 판별로 최초 오류 집계(`errors`), 완료 문단 수(`done`), 전체 수(`total`), 예상 호출 상한(`max_calls`)과 현재 상태가 남는다. 보고서는 실험용 `data/check63/` 또는 서비스용 `data/annual/`의 `repair-*.json`이다.
- **실행** · 한 배치에 최대 16개다. `--budget`은 이 명령의 요청 상한(0~200, 기본 200)이다. 실제 요청이 필요할 때 저장된 키가 없으면 중단한다. 전송 시도 전 공용 장부의 일일 한도도 검사한다. 보고서의 `attempts`에는 장부에서 거절된 시도도 포함될 수 있다. 실제 전송 수는 장부와 대조한다.
- **재개** · `ready`이면 종료 코드 0이다. `empty`나 `incomplete`이면 1이다. `round_budget`은 회차 상한, `quota_exhausted`는 로컬 장부 한도다. 한도 회복 후 같은 DB에 복구 명령을 다시 실행한다. 제공자가 재시도를 미루도록 요청하면 즉시 재전송하지 않는다. 저장과 검증이 끝난 배치는 건너뛴다. 전송 직후 기록 전에 강제 종료되면 해당 배치를 다시 요청할 수 있다.
- **설정 오류** · 지정한 모델·차원이 맞지 않으면 복구를 중단한다. 기존 폴더를 삭제하지 말고 구축 당시의 모델과 차원으로 맞춘다. 새 모델을 사용하려면 별도 경로에 새 색인을 구축해야 한다. 이 명령은 모델을 자동 교체하지 않는다.
- **원문과 기준값** · 색인 폴더의 `verified/`에는 문서 판별로 저장된 벡터 값의 SHA-256이 들어간다. 서비스 DB `news.sqlite3`는 확인된 검증값을 `news.sqlite3.filings/checksums/`에도 따로 보관한다. 기본 파일이 누락되면 실행기와 정기 복구가 모델·차원과 문서별 확인값을 대조해 보관 사본으로 복원한다. 두 파일이 모두 없는 기존 벡터는 정상으로 등록하지 않는다. 검증된 백업에서 복원한다. 검증값이 없는 초기 6.3 실험용 DB는 신뢰할 수 있는 자료인지 별도로 확인한 뒤에만 `--repair --budget 0`으로 초기 기준값을 기록한다. 기준값이 손상됐거나 원문이 맞지 않으면 `source_or_receipt_error`로 보류한다. 원문과 기준 파일부터 확인한다. Chroma 저장소 자체가 열리지 않는 상황은 백업 복원 범위다.

### 격리 재현

6.3의 검증된 10개사 실험 DB(2,450행)가 있을 때만 실행한다. 원본 작업을 멈추고 여유 공간을 확인한다. 실행할 때마다 `data/check63/repair-trials/`에 새 사본을 만들며 원본에는 손상을 만들지 않는다.

- `uv run --frozen python -m app.repair_trial --offline`은 저장된 벡터로 처리한다.
- `uv run --frozen python -m app.repair_trial --live`는 실제 Qwen3로 복구 2회와 한국어 검색 10회, 최대 12회 요청한다. 공용 DB에는 사용량이 남는다. 장부 대조를 위해 다른 모델 실험은 함께 실행하지 않는다.
- `uv run --frozen python ../docs/audit64.py <실험폴더> <6.3의_실제_색인_보고서.json>`으로 입력 해시, 색인, 장부와 검색 순위를 다시 확인한다. 기준 보고서는 6.3의 한국어 검색 결과가 있는 파일을 사용한다. `matched_at_rank`는 상위 5개씩 50개 중 동일 순위로 다시 검색된 문단 수다.

## 6.3-A 연차보고서 변경 추적

[기준과 결과](../docs/검증결과.md#63-a-신규정정-추적과-재임베딩) · [목록](app/sec_watch.py) · [반영](app/annual_sync.py) · [검사](tests/test_sec_watch.py)

먼저 아래 6.3에서 같은 대상의 초기 구축을 끝낸다. 서버가 이 명령을 대신 실행하지 않는다. 같은 DB와 색인을 쓰는 명령은 한 번에 하나만 실행한다. 아래 명령은 `backend`에서 실행한다.

| 목적 | 명령 | 외부 요청과 저장 범위 |
|---|---|---|
| SEC 목록만 확인 | `uv run --frozen python -m app.sec_watch --check` | 연락용 이메일 입력. 10개사씩 두 번, 첫 회 완료 60초 뒤 재조회. 별도 check-watch 폴더에만 기록. 모델 0회 |
| 한 번 반영 | `uv run --frozen python -m app.sec_watch --sync` | 실험 DB. 등록된 10개사 목록 및 필요한 원문을 받고 새 임베딩이 필요할 때 저장된 키 사용 |
| 주기 반영 | `uv run --frozen python -m app.sec_watch --watch` | 실험 DB. 시작할 때 이메일 입력과 키 설정 확인. 즉시 한 번 처리하고 각 회차 종료 6시간 후 반복. Ctrl+C로 종료 |

**서비스 DB를 갱신하려면** 서비스용 초기 구축 후 `--sync` 또는 `--watch`에 `--service`를 붙인다. `--check`의 진행 위치는 반영용과 분리된다. 신규 10-K와 같은 결산기 10-K/A 중 사업·위험 항목이 모두 확인된 경우에만 새 판을 완성한다. 같은 모델·차원에서 재사용할 수 있는 본문은 새 판의 출처만 갱신해 저장한다. 원래 판도 유지한다. 한 회차 임베딩은 최대 200회로 제한했다. 이는 프로그램에서 정한 상한이다. 키는 서버 설정을 사용한다. 연락처는 터미널에 입력한다.

- `<DB파일>.filings/tracking/`에 회사별 진행 위치, 처리 상태, 해시별 원문과 회차 보고서가 남는다. 해당 폴더를 지우거나 DB만 복원하면 보류 상태와 시점 확인이 깨질 수 있다. 기존 백업만으로 전체 추적 상태 복원이 보장되지 않는다.
- `history_gap`은 초기 공시나 마지막 확인 문서가 최근 목록에서 빠진 경우다. 해당 기업의 진행 위치를 갱신하지 않는다. 과거 목록 보충은 별도 확인이 필요하다. `review_partial_amendment`는 정정 범위 확인이 필요한 상태다. 해당 결산기의 정정 이후 근거 노출을 보류한다. 이미 검토한 예외는 TSLA·AMD의 지정된 두 제출번호뿐이다.
- SEC 403·429·503, 모델 오류, 회차 한도 소진 시 중단한다. 원인을 해결하고 같은 대상에 다시 실행하면 저장한 입력과 색인을 대조해 남은 부분을 처리한다. 직전 성공 배치가 디스크에 저장되기 전 종료된 경우에는 다시 요청할 수 있다.

### 정정 시험 재현

6.3 실험용 원문이 있어야 한다. `uv run --frozen python -m app.revision_trial --offline`은 모의 벡터, `uv run --frozen python -m app.revision_trial --live`는 실제 Qwen3를 사용한다. Apple 원문과 **시험용으로 만든 정정본**만 새 실험 폴더에 넣는다. 실호출은 최대 11회이며 공용 사용량에 반영된다. 실행 후 출력된 result.json의 **상위 폴더**를 `uv run --frozen python ../docs/audit63a.py <실험폴더>`에 전달하면 추가 호출 없이 원문 차이, 전송 내역, 재시작 검색을 확인할 수 있다. 실호출 장부를 시간으로 대조하므로 동시에 다른 모델 실험을 돌리지 않는다.

## 6.3 실제 기업 10개 공시 준비

[실측과 한계](../docs/검증결과.md#63-최신-유효-공시와-색인) · [수집](app/sec_annual.py) · [본문](app/annual_parts.py) · [구축 명령](app/annual_setup.py) · [회귀 시험](tests/test_annual_setup.py) · [독립 검산](../docs/audit63.py)

**첫 실행** · backend에서 다음 두 방식 중 하나만 고른다. 각자 사용할 SEC 연락처와 RNGD 프로젝트 키가 필요하다. 키는 로컬 설정을 우선 사용한다. SEC 제출 목록과 원문을 먼저 확인한 다음 예상 호출 상한을 출력한다. 키가 이미 설정돼 있으면 별도 입력 없이 시작된다.

| 목적 | 명령 |
|---|---|
| 별도 DB에서 공시 수집부터 검색까지 | `uv run --frozen python -m app.annual_setup --run` |
| 서비스 DB에 기업·공시·색인 준비 | `uv run --frozen python -m app.annual_setup --run --service` |
| 서비스 공시와 색인 재검사, 외부 요청 없음 | `uv run --frozen python -m app.annual_setup --verify --service` |

실험 자료는 `data/check63/`, 서비스 원문과 보고서는 `data/annual/`에 저장한다. 서비스 SQLite는 `data/news.sqlite3`, 색인은 기본 경로에서 `news.knowledge.chroma`다. Windows 비 ASCII 경로는 기존 대체 경로 규칙을 따른다. 실험도 실호출 장부는 서비스 SQLite에 기록한다. 키를 공유하는 여러 PC의 사용량까지 자동 합산하지 않는다. 같은 색인에 두 작업을 동시에 실행하지 않는다.

### 단계별 재현

아래는 실험 DB에 대한 한 번의 실행 순서다. 이미 `--run`을 했다면 검증 단계만 실행한다. 원문과 색인이 그대로면 `--verify`로 확인한다. `--index`는 누락 문단만 임베딩하지만 검색 질문을 다시 보낸다.

```powershell
uv run --frozen python -m app.sec_annual --fetch
uv run --frozen python -m app.annual_setup --prepare
uv run --frozen python -m app.annual_setup --index
uv run --frozen python -m app.annual_setup --verify
```

1. SEC 식별용 이메일은 SEC로만 전송한다. 회사별 최근 제출 목록에서 10-K 후보를 접수 시각 역순으로 최대 3개 확인한다. 일수 제한은 없고 별도 과거 목록 파일까지 탐색하지 않는다. 1초 간격으로 최대 40회 요청하며 403·429·503은 남은 요청을 중단한다. 링크를 따라 외부 사이트로 이동하지 않는다.
2. 10-K/A가 있으면 검토한 원본·정정본 번호 조합만 허용한다. 나머지는 후보 보류 사유를 남긴다. 목록·CIK·티커·본문 식별자·사업과 위험 경계·내용 해시를 확인한다. 접수 시각은 공개 시각의 대체값이다. `--prepare`와 `--verify`는 저장한 원문을 다시 등록하므로 읽기 전용 명령은 아니다.
3. Qwen3-Embedding-8B 4,096차원, 한 묶음 16개, 전송 재시도 0회다. 호출 예산은 문서별 남은 문단 묶음 수와 기업별 질문 1회다. 실행당 200회를 초과할 것으로 예상되면 중단하는 프로젝트 내부 제한이 있다. 한도·통신 문제로 중단되면 원인을 해소한 뒤 동일 폴더의 `--index`로 이어간다. 서비스 실행이었다면 `--service`도 붙인다.
4. `report-*.json`의 상태, 실패 사유, 기업별 문단 수와 검색 결과를 확인한다. 최초 빈 실험 DB에서 실행한 색인 보고서와 직후 재검증 보고서를 순서대로 지정하면 `uv run --frozen python ../docs/audit63.py <색인보고서> <재검증보고서>`로 원문·식별자·호출 수를 교차 검사할 수 있다. 같은 시간에 다른 모델 요청이 있거나 초기 DB가 비어 있지 않으면 이 검산은 실패할 수 있다.

원문과 키는 Git에 넣지 않는다. 공시 준비는 별도 실행 명령이다. 서버만 시작하면 공시를 준비하지 않는다. 최초 구축 뒤 자동 추적은 [작업자의 --sync 옵션](#65-뉴스-자동-처리-작업자)으로 켠다. 이 단계만 실행해도 실제 뉴스가 자동으로 들어오지는 않는다.

## 6.2-B 보조 피드와 공급량 조사

[측정값과 이용 조건](../docs/검증결과.md#62-b-공급량과-이용-조건) · [처리 흐름](../docs/로직흐름도.md) · [조사 코드](app/supply_audit.py) · [기간 검산](../docs/audit62b.py)

기존 네 기관은 기본값을 유지한다. 백악관 팩트시트는 같은 발행기관의 추가 피드다. 다음 명령은 backend 폴더에서 **테스트 DB**로 한 번씩 실행한다. 외부 NPU 키가 필요 없다.

```powershell
uv run --frozen python -m app.us_feeds --check --facts
uv run --frozen python -m app.supply_audit --check
```

- 첫 명령은 기본 네 피드에 팩트시트를 더한다. 팩트시트 재조회 최소 간격은 60분이다. 상시 실행은 하지 않는다. 시험 DB·XML·결과는 `data/check62b/<실행 ID>/`에 저장한다. `--check`를 `--run`으로 바꾸면 서비스 DB에 기록하므로 점검 때 바꾸지 않는다.
- 둘째는 NVIDIA·AMD IR과 BLS의 RSS 목록만 확인한다. 실제 뉴스로 등록하지 않는다. 응답 원문과 연락처는 저장하지 않는다. 시각·해시·유형·집계 정보는 별도 실행 폴더의 `counts.json`에 남긴다. 일부 실패 시 0이 아닌 종료 코드와 발행처별 상태를 확인한다.
- SEC를 더하려면 둘째 명령 대신 `uv run --frozen python -m app.supply_audit --check --sec`를 쓴다. 연락용 이메일을 숨김 입력하면 SEC 요청 헤더로만 전송한다. 빈 입력은 SEC를 생략한다. API 키를 넣지 않는다. 403·429·503 때 남은 SEC 요청은 중단한다. 회사 10개를 조회하는 기능은 공급량 조사 전용이며 공시 구축과 다르다.
- 5피드 점검이 성공했으면 아래처럼 재생한다. 기간 비교에는 가까운 시간에 수집한 점검 두 개를 사용한다. 오래된 실행과 섞지 않도록 폴더명을 확인한다.

```powershell
$feed = Get-ChildItem .\data\check62b\*\result.json | Sort-Object LastWriteTime -Descending | Select-Object -First 1
$survey = Get-ChildItem .\data\check62b\*\counts.json | Sort-Object LastWriteTime -Descending | Select-Object -First 1
uv run --frozen python ..\docs\audit62a.py $feed.DirectoryName
uv run --frozen python ..\docs\audit62b.py $feed.DirectoryName --counts $survey.FullName
```

첫 검산은 저장 내용과 가상 장애 복구를 대조한다. 둘째 검산은 더 이른 기준 시각을 택해 24시간·7일·30일의 고유 건수와 일별 최고·빈 날을 계산한다. `--counts` 없이도 피드 검산은 가능하다. [GDELT Project](https://www.gdeltproject.org/)의 같은 기준일 TimelineVolRaw 일별 JSON이 있으면 `--gdelt 파일경로`로 더한다. 집계가 빠진 날짜는 미측정이다. 재현 시점의 피드와 외부 집계는 바뀔 수 있다.

## 6.2-C 관심 기업 수시 공시 수집

[수집기](app/company_filings.py) · [시험](tests/test_company_filings.py) · [검증 결과](../docs/검증결과.md#62-c-관심-기업-수시-공시)

서비스 작업자가 선택된 기업의 SEC 수시 공시(8-K, 8-K/A)를 기존 다섯 피드와 함께 확인한다. 별도 명령은 없다. NPU 키와 공시 색인은 수집에 필요하지 않다. 분석 데이터 준비(10-K 색인)는 기업 판정 단계에서만 필요하다.

- **대상** · 선택된 기업 중 [등록 목록](app/sec_annual.py)에 있는 10곳이다. 기업마다 출처를 하나씩 먼저 등록하고 `SourceScope("US", company_id=...)`로 연결한다. 간격은 15분, 최초 조회 범위는 최근 30일이다. 실험 모드(`trial`)는 기존 다섯 피드만 사용한다.
- **본문** · 표지와 서명을 빼고 항목별 본문을 앞에, 첨부 보도자료(EX-99)를 뒤에 붙여 최대 12,000자를 저장한다. 제목은 `회사 8-K: 항목 이름`이다. 첨부만 있는 공시(9.01)는 제외한다.
- **실패** · 403·429·503이면 같은 서비스 폴더의 10-K와 8-K 수집이 모두 기다린다. 최소 15분과 SEC가 요청한 대기 시간 중 긴 쪽을 따른다. 회사 변경이나 재시작 후에도 적용된다. 다른 다섯 피드는 계속 확인한다. 일시적인 원문 오류는 하루 동안 재시도한 뒤 격리한다.
- **식별과 복구** · CIK와 티커를 확인한다. 접수 시각을 확인할 수 없는 행은 격리하고, 같은 기업의 같은 제출번호는 한 번만 저장한다. 다른 제출번호의 정정본은 별도다. 보류·격리된 원문 주소가 바뀌면 다음 허용 주기에 다시 확인한다.
- **상태** · 터미널에 10-K와 8-K를 따로 표시한다. 8-K는 DB에 저장된 기업별 마지막 성공, 실패, 격리와 재시도 기록을 확인한다. 대기가 끝나도 재확인 전에는 정상으로 표시하지 않는다. 마지막 성공이 30분을 넘으면 최근 확인이 필요하다고 알린다.
- **분류** · 실적, 생산·판매량, 제품, 계약, 인수합병, 최고경영진 교체, 구조조정, 보안 사고, 소송은 카드로 만든다. 회사채·주식 발행, 주주총회 투표, 정관 변경, 임원 보수, 사외이사 한 명의 변동은 제외한다. 모든 항목을 모델이 본문으로 판단한다.
- **카드** · 기존 카드 규칙처럼 금액과 수치를 쓰지 않는다. 실적 카드도 "이번 분기 매출 성장"까지만 나온다. 수치는 원문 링크에서 확인한다.
- **연락처** · 통합 실행과 --sync는 저장된 연락처를 사용하고, 없으면 입력받는다. 이 연락처는 SEC 요청 헤더에만 넣으며 작업자 보고서에는 넣지 않는다. 수집기 단독 호출에서 연락처를 생략하면 프로그램 이름을 보낸다.

## 6.2-A 미국 공식 발표 4곳 수집

[수집 코드](app/us_feeds.py) · [장애 시험](tests/test_us_feeds.py) · [실측](../docs/검증결과.md#62-a-실제-공급량과-장애-격리) · [오프라인 검증](../docs/audit62a.py)

`backend`에서 아래 두 방식 중 하나를 실행한다. API 키는 쓰지 않는다. 한 번의 명령으로 네 곳을 독립적으로 확인하고 종료한다. 수집한 글은 SQLite에서 분석 대기 상태다. 주기 실행은 [별도 작업자](#65-뉴스-자동-처리-작업자)가 맡는다.

| 목적 | 명령 |
|---|---|
| 별도 DB로 1회 점검 | `uv run --frozen python -m app.us_feeds --check` |
| 실제 서비스 DB로 1회 수집 | `uv run --frozen python -m app.us_feeds --run` |

점검은 `data/check62a/<실행 ID>/`에 각 출처 응답, `test.sqlite3`, `result.json`을 남긴다. 원문 및 DB는 Git에 넣지 않는다. 점검 직후 다음 명령을 실행하면 점검 DB를 읽기 전용으로 열고, 별도 임시 DB에서 출처별로 429를 모의해 복구 결과까지 비교한다.

```powershell
$check = Get-ChildItem -Directory .\data\check62a | Where-Object Name -Match '^\d{8}T\d{12}Z$' | Sort-Object Name -Descending | Select-Object -First 1
uv run --frozen python ..\docs\audit62a.py $check.FullName
```

### 출처와 저장 범위

| 원발행 주체 | 수집 경로 | 저장할 자료와 주의점 |
|---|---|---|
| 연방준비제도 이사회 | [통화정책](https://www.federalreserve.gov/feeds/press_monetary.xml) | [기존 수집기](#62-연준-공식-발표-수집)를 그대로 호출한다. 발표 HTML 문단만 읽는다. |
| 미국 노동부 | [보도자료](https://www.dol.gov/rss/releases.xml) | 고용·실업수당·노동정책 등의 RSS 설명을 저장한다. 노동부의 HTTP 원문 주소는 같은 호스트의 HTTPS로 통일한다. |
| 미국 에너지정보청 | [Today in Energy](https://www.eia.gov/rss/todayinenergy.xml) | 에너지 동향의 RSS 요약을 저장한다. 전체 기사나 그래프는 포함하지 않는다. |
| 미국 백악관 | [대통령 조치](https://www.whitehouse.gov/presidential-actions/feed/) | 무역·산업 정책 등을 포함한다. 피드의 공식 본문 문단만 추출하고 메뉴와 전재 문구를 제외한다. 모든 항목이 경제 관련인 것은 아니다. |

[연준](https://www.federalreserve.gov/disclaimer.htm) · [노동부](https://www.dol.gov/general/aboutdol/copyright) · [에너지정보청](https://www.eia.gov/about/copyrights_reuse.php) · [백악관](https://www.whitehouse.gov/copyright/)의 이용 안내를 참고한다. 정부가 직접 제공한 텍스트에 한정한다. 출처·발표일·원문 링크를 유지하고 제3자 권리 표시 자료를 제외한다. EIA 번역을 표시할 때는 번역 주체도 명시한다. 시각은 RSS가 제공한 값이며 실제 최초 공개 순간을 독립 검증한 값은 아니다.

### 장애가 생기면

- 기본 확인 간격은 출처별 최소 15분이다. 점검은 매번 빈 DB를 만들기 때문에 예약용으로 쓰지 않는다. 429는 서버의 대기 지시와 기본 간격 중 긴 쪽을 따른다. 실패한 출처는 기존 성공 위치를 유지한다. 다음 회차에 피드에 남은 URL을 다시 대조한다.
- 같은 서비스 DB에는 `Collectors` 인스턴스 하나를 유지한다. `submit()`은 출처별 작업을 즉시 반환한다. 아직 실행 중인 출처만 건너뛴다. 6.5에서 예약할 때는 이전 회차가 전부 끝나기를 기다리지 않고 다시 호출한다. 별도 명령을 중복 실행하거나 기존 연준 명령과 동시에 실행하지 않는다.
- 정상 빈 피드와 장애를 구별한다. `results`에서 출처별 `ok`, `waiting`, `disabled`, `error`와 `quarantined`를 확인한다. 한 곳이 실패해도 나머지 저장은 유지된다. 점검 중 저장 건수가 0인 출처가 있으면 완전 성공으로 표시하지 않는다.
- 새 세 피드에서 불완전한 URL과 한 응답 내 서로 다른 내용이 같은 URL을 쓰는 경우 모두 `<DB>.quarantine/`에 보류한다. 동일 항목의 반복은 한 번만 센다. 모든 링크가 잘못되면 해당 출처는 오류다. 회차 간 같은 URL의 변경분은 기존 `<DB>.corrections/`에 보존한다. 두 폴더를 6.5-C 복원 범위에 포함한다.
- 발행 기관과 도메인은 분리돼도 네트워크, DNS, 저장 공간과 SQLite는 공유한다. 같은 사건을 서로 보도했을 때 신뢰도를 네 배로 계산할 수 없다. 서비스 중단으로 피드에서 사라진 자료의 복구는 6.7-A에서 따로 확인한다.

## 6.2 연준 공식 발표 수집

[수집기](app/fed_feed.py) · [시험](tests/test_fed_feed.py) · [검증 결과](../docs/검증결과.md#62-연준-공식-발표-수집) · [오프라인 대조](../docs/audit62.py)

`backend`에서 다음 두 방식 중 하나를 선택한다. 실행 한 번에 연준 통화정책 RSS 한 차례를 확인한다. 키와 NPU는 사용하지 않는다. 원문이 SQLite의 `pending`에 저장되면 이번 단계는 끝난다. 카드 발행과 주기적 실행은 [6.5 작업자](#65-뉴스-자동-처리-작업자)에서 연결한다.

| 목적 | 명령 | 저장 위치 |
|---|---|---|
| 실수집 점검 | `uv run --frozen python -m app.fed_feed --check` | 매번 새 `data/check62/<UTC 실행 ID>/`에 테스트 DB, 받은 RSS·HTML, 결과 JSON |
| 로컬 서비스 DB로 1회 수집 | `uv run --frozen python -m app.fed_feed --run` | `data/news.sqlite3`에 출처 등록과 기사 저장. 점검용 파일을 복사하지 않는다. |

점검 성공 후 같은 PowerShell에서 아래 명령으로 결과를 확인한다. 이 명령은 가장 최근 점검이 실패했다면 중단한다. 이전 성공을 최신 결과로 표시하지 않는다.

```powershell
$check = Get-ChildItem -Directory .\data\check62 | Where-Object Name -Match '^\d{8}T\d{12}Z$' | Sort-Object Name -Descending | Select-Object -First 1
uv run --frozen python ..\docs\audit62.py $check.FullName
```

### 수집 규칙

- [연준 공식 목록](https://www.federalreserve.gov/feeds/feeds.htm)에서 [통화정책 RSS](https://www.federalreserve.gov/feeds/press_monetary.xml)만 사용한다. [연준 자료 이용 안내](https://www.federalreserve.gov/disclaimer.htm)에 따라 발행자와 링크를 보존한다. 별도 권리 표시 자료, 외부 링크, 사진·도표·PDF는 대상에서 제외한다. 본문은 공식 페이지의 발표 영역만 읽는다. 별도 첨부에만 담긴 수치나 회의록 전문은 확보하지 않는다.
- 최초에는 피드에 남은 목록을 읽는다. 다음에는 공개 시각과 관계없이 모든 URL을 확인한다. 같은 시각의 서로 다른 발표, 늦게 추가된 과거 발표도 대상이다. 공개 시각을 UTC로 변환한다. 발행처, 제목, 발표 URL, 본문, 내용 해시, 저장 시각을 기록한다. 원문 자료를 실행 지시로 사용하지 않는다.
- 같은 DB에서는 최소 15분 간격이다. 원문 요청 전 1초씩 쉰다. 둘 다 프로젝트 설정이다. 응답당 2,000,000바이트, 피드당 50개까지 수용하고 초과 시 오류로 남긴다. 운영 시 같은 DB에서 한 수집기만 실행한다. `--check`는 매번 새 DB를 만들므로 반복 예약에 쓰지 않는다.
- `sources.cursor_value`는 확인한 최신 공개 시각과 최근 URL별 제목·시각 요약값, 본문 확인 시각을 담는다. 제목·시각이 바뀌면 다시 받고, 그대로인 URL은 피드에 남아 있는 동안 24시간 후 첫 조회에 본문을 다시 확인한다. 정상 빈 목록은 성공 처리하되 기존 위치를 유지한다.
- 같은 URL에 달라진 제목·시각·본문이 발견되면 `<DB>.corrections/<내용 해시>.json`을 먼저 저장한다. 기존 기사는 유지하며 새 카드나 정정 확정으로 자동 발행하지 않는다. DB 저장 실패로 정정 파일만 남아도 재실행 시 동일 파일을 대조해 재사용한다. DB·공시 외에 이 폴더도 6.5-C 복원 대상으로 삼는다.
- `ok`는 이번 회차 성공, `waiting`은 다음 요청 가능 시각 대기, `disabled`는 중지된 출처다. `error`이면 처리 위치를 유지하고 오류 코드와 다음 시각을 남긴다. 429 등에서 `Retry-After`가 길면 그 시각까지 기다린다. 네트워크·저장 장애 후 같은 DB로 재호출한다. 한 원문이라도 실패하면 해당 묶음을 저장하지 않는다. 피드 밖으로 밀려난 항목까지 복구했다는 의미는 없다.

## 6.1 사건 분류 적용 범위

[원본과의 대조](../docs/검증결과.md#61-사건-분류-대조) · [독립 시험](tests/test_event_integration.py) · [작업자](app/pipeline.py)

- 분류 응답의 지표·기간은 문자열이어야 한다. 이름이 불명확한 물가 등은 기존처럼 지표 없이 비교한다. 후보 비교에서 신규는 정수 0, 중복·후속은 목록 안의 정수 번호만 받는다. 유효하지 않으면 형식을 한 번 더 묻는다. 두 번 실패하면 카드 저장 없이 작업자 재시도 규칙을 따른다.
- 공식 출처에 서버가 `SourceScope(country="US", institution="BEA")`를 설정하고 제목이 `GDP (Second Estimate), 3rd Quarter 2026`처럼 단계와 분기를 명시해야 GDP 단계 규칙을 사용한다. 정규화한 국가·기관, 지표, 대상 분기가 일치해야 한다. 지원 제목은 [GDP_TITLE](app/classify.py)에 한정된다.
- 기존 공식 카드와 새 발표에서 단계를 모두 확인한 경우, 더 늦은 단계이고 공개 시각이 이전보다 빠르지 않으면 수치가 같아도 후속으로 판단한다. 이전 단계나 늦게 도착한 과거 발표는 링크만 추가한다. 공식 후속의 본문 600자 조건도 그대로 적용한다. 같은 단계에서 수정치가 나왔거나 단계가 불명확하면 기존 후보 비교를 사용한다.
- 기존 DB의 `release_stage`와 `event_updates.change_ko`를 사용한다. 이전 카드의 단계를 임의로 채우지 않는다. 별도 DB 이전은 없다. 연준과 별개로 BEA 출처를 등록할 때 실제 제목 형식을 확인한다.

## 5.4-A 사건 이름표와 동시 저장

[분류 함수](app/classify.py) · [동시 저장 시험](tests/test_event_scope.py) · [개발 기록](../docs/개발기록.md#작업-54-a-사건-중복과-범위-오류-방지)

공식 발표와 언론 보도가 동시에 들어와 둘 다 신규라고 판단해도, 먼저 한 건을 저장하면 두 번째는 갱신된 후보를 다시 확인한다. 다른 사건으로 판정하면 별도 카드를 만들 수 있다. 이 함수는 기사 한 건을 처리하는 도구다. 저장된 기사에서 시작하는 한 건 처리 방법은 [5.4-B](#54-b-기사-한-건-처리)를 참고한다.

### 호출 순서

1. 유효한 `db.claim_next()` 결과에 서버가 확인한 발표 국가와 통계 작성 기관을 `country`, `institution`으로 더한다. 예를 들어 미국 인구조사국 발표를 재보도한 기사에는 같은 코드 `US`, `Census`를 쓴다. 언론사 이름인 `publisher`는 그대로 둔다. 현재 선점 결과에는 두 코드가 자동으로 채워지지 않는다.
2. `label = label_article(client, job)`으로 종류·지표·기간을 확인한다. `label.is_event`가 참인 경우에만 `apply_classified(db, client, job, label, card_for)`에 넘긴다. `card_for(match)`는 해당 판정에 맞게 검증을 끝낸 카드 필드를 반환하는 호출자 함수다. 출처만 추가하는 `attach`에서는 부르지 않는다.
3. `match_event`는 `compare_candidates`로 같은 범위의 지표·기간이 일치하는 카드를 먼저 찾는다. 없으면 앞뒤 7일의 최대 20장을 비교한다. 국가와 기관은 대소문자·전각·공백을 정리한 뒤 각각 일치해야 한다. 양쪽 모두 값이 없으면 같은 미확인 범위에서 비교한다. 한쪽에만 있으면 분리한다. 지역·기관 별칭 번역은 하지 않는다. 이 기준은 잘못 묶이는 일을 줄이지만 자료에 코드가 빠지면 같은 사건이 나뉠 수 있다.
4. 저장 직전 SQLite 쓰기 트랜잭션에서 신규 후보를 같은 조건으로 다시 읽는다. 후보가 달라지면 `StaleCandidate`를 발생시키고 변경을 취소한다. `apply_classified`는 이름표를 재사용해 비교부터 한 번만 다시 시도한다. 두 번째 충돌이나 작업 기한 만료는 호출자가 처리한다. 모델 호출과 카드 준비 중에는 쓰기 잠금을 잡지 않는다. 재비교에 필요한 모델 전송도 기존 장부에서 한도를 차감한다.
5. `apply_result`가 반환한 `event_id`, `revision`, `action`으로 실제 저장 결과를 확인한다. 새 판정에 맞춰 `card_for`가 두 번 호출될 수 있으므로 이 함수 안에서 DB 저장이나 알림 발송을 하지 않는다.

### 연결할 때 지킬 점

- 저수준 함수를 직접 쓸 때는 `candidates=match.candidates`를 **빈 목록일 때도 그대로** 전달한다. 조회 조건이 붙어 있으므로 일반 리스트나 JSON으로 복사하면 신규 후보 재검사가 동작하지 않는다. 조회 후 국가나 기관이 새로 확인되면 해당 값을 반영해 다시 조회한다.
- 이 보호는 이름표 경로에서 동일한 후보 집합을 다시 보는 경우에 적용된다. 조회 기간·후보 수 밖의 자료나 서로 다른 국가·기관 코드, 실제 모델의 중복 오판까지 방지하지는 않는다. 기존 1.3 방식과 5.6 비교 평가의 입력 조건은 따로 관리한다.

## 5.4-B 기사 한 건 처리

[처리기](app/pipeline.py) · [전용 시험](tests/test_pipeline.py) · [개발 기록](../docs/개발기록.md#작업-54-b-기사-처리와-기업-재판정)

**키 없이 재현하기** · backend 폴더에서 `uv run --frozen python -m pytest tests/test_pipeline.py -q`를 실행한다. 테스트는 합성 기사, 모의 RNGD 전송, 임시 SQLite, 로컬 공시 전용 Chroma를 사용한다. Windows 임시 경로가 길면 `--basetemp`에 새로 만든 짧은 전용 경로를 지정한다. pytest는 해당 경로의 기존 내용을 지운다.

**서버에서 연결하기** · 다음은 수집기가 `db.save_batch`로 자료를 넣은 뒤 호출하는 예다. 기존 DB는 [복원본을 v4로 전환](#복원한-파일을-v4로-전환)한다. `db`와 `index`는 같은 DB와 모델 설정으로 준비한 객체다. `settings`는 서버의 RNGD 설정이고 실제 설정을 사용하면 호출량이 차감된다. `source_id`와 `company_id`는 각각 서버에서 확인한 출처 ID와 등록된 기업 ID다.

```python
from app.pipeline import NewsWorker, SourceScope

worker = NewsWorker(
    db, settings, index=index, company_ids=[company_id],
    sources={source_id: SourceScope(country="US", institution="Census")},
)
result = worker.run_once()
```

- **입력** · 하나의 DB에서 분석 프로세스를 하나만 운영한다. 작업자는 실행할 때 대기 기사 한 건을 처리한다. 브라우저 조회는 작업자를 실행하지 않는다. 주기적 RSS 수집, 실행 예약, 화면 연동은 별도다.
- **출처** · 개인 종목 보도는 기본적으로 제외한다. [제안] 특정 기업의 전용 공식 채널을 검토한 경우에만 `SourceScope(country="US", company_id=company_id)`로 등록한다. 해당 기업의 새 공식 발표를 분류 대상으로 허용하되 관련성은 공시와 별도로 대조한다. `official`은 서버의 출처 등록 정보이며 URL 소유자를 검증해 주지는 않는다. 혼합 피드에 하나의 발표 기관을 일괄 지정하지 않는다.
- **결과** · `excluded`는 정상 제외다. `pending`은 다음 시도를 기다린다. 모델 오류나 잘못된 초안은 최대 세 번 선점 후 `failed`가 된다. `stale`은 작업 기한이나 소유권이 바뀐 상태다. `done`의 기업별 상태는 카드 저장과 구분한다. 공시·색인 미준비는 `pending`, 모델의 근거 부족은 `held`, 판정 실패는 `failed`로 남고 일반 카드는 유지된다.
- **카드** · 발표 제목과 허용된 본문 앞 4,000자에서 한국어 필드, 중요도 1~5, 원문과 동일한 수치·부호·일부 단위를 확인한다. 잘못된 초안은 한 번 더 요청한다. 어휘 대조라서 문장 의미와 수치의 주체까지 보증하지 않으며, 같은 값의 단위 변환이나 번역도 보류될 수 있다.
- **재판정** · 실제 저장 결과가 신규·최초 공식 전환·후속이면 기업마다 최신 버전의 근거를 찾는다. 같은 사건 판을 한 번에 처리할 때 검색 벡터를 한 번만 만들고 준비된 기업 사이에 재사용한다. 나중에 다른 기업이 준비되면 검색 벡터를 다시 만든다. 기사 벡터는 저장하지 않는다. 출처만 붙인 경우에는 기존 판정을 유지한다.
- **재시작** · 카드 저장 직후 중단됐으면 같은 설정에서 `worker.resume_one()`으로 미판정 최신 카드 한 장을 처리한다. 대기 기사가 없을 때 `run_once()`도 이를 확인한다. 이 처리기로 만든 최신 버전 중 선택한 기업에 판정 행이 없는 조합을 먼저 확인하고 [공시 준비를 기다리던 조합](#64-a-공시-준비-후-기업-판정-재개)을 이어서 처리한다. `resumed`는 보완 실행이며 남은 일이 없으면 `None`이다. 기존 `failed`는 [별도 복구](#실패한-기업-판정-복구)로 처리한다. 프로세스 중단 직전에 보낸 외부 요청은 과금됐을 수 있다.

## 5.5 공식 발표 한 건과 RNGD 실험

[실험 코드](app/live55.py) · [검증 기준](../docs/tasks-prd-관심기업브리핑.md#55-검증-기준) · [실행 결과](../docs/개발기록.md#작업-55-미국-공식-자료와-실제-npu-연동)

실험은 과거 [미국 연방관보의 수출통제 규정](https://www.govinfo.gov/content/pkg/FR-2023-10-25/html/2023-23055.htm)을 지금 한 번 받는다. 정기 수집기나 실시간 속보 시험은 포함하지 않는다. 2.5의 엔비디아 FY2023 원문 스냅샷, 완성된 Qwen3 색인과 같은 모델 설정이 있는 PC에서 실행한다. 키는 명령줄에 적지 않는다.

```powershell
# backend 폴더에서 모델 설정과 공시 색인 289문단을 먼저 검사한다. 외부 요청은 없다.
uv run --frozen python -m app.live55
# 실제 수집과 추론이 필요할 때만 실행한다. 원문 확인 후 저장한 서버 키를 사용한다.
uv run --frozen python -m app.live55 --run
```

- 원문 수집 경로에는 키를 보내지 않는다. 지정된 문서와 기관, 공람 접수 시각을 대조한 후 제목과 이번 변경을 설명하는 요약 구간을 사용한다. 연방관보 발행일은 10월 25일, 실험에서 쓰는 공람 접수 시각은 2023년 10월 18일 12:45 UTC다.
- 공시 색인 복사본과 별도 SQLite로 처리한다. 모델 요청은 실사용 DB의 공용 장부에 기록한다. 기본 6회에 형식 보정 최대 2회를 허용한다. 다른 PC의 사용량까지 합산하지는 못한다.
- 실제 FastAPI 앱을 같은 프로세스에서 호출한다. 일반 목록, 맞춤 카드, 첫 질문과 후속 질문을 점검한다. 재입력은 수집한 같은 데이터를 다시 넣는다. 공시 없는 대조군은 복제한 실험 DB에서만 만든다.
- 종료 후 `data/filings/live55-*.json`에 식별자·판정·검증된 답변·요청 시간이 남는다. 이 파일은 Git에서 제외한다. `checks_passed`가 참이어도 원문과 문단을 읽어 의미가 맞는지 확인한다. 오류가 있으면 `error`, `saved`, `calls`를 확인한다. 자동 재실행하지 않는다.

## 공시 포함 백업과 복원

관심 기업 카드를 옮길 때는 [공시 포함 복사](app/filing_backup.py)를 쓴다. DB에는 문단 파일의 해시와 근거 위치가 있고, 실제 문단은 DB 옆의 `<DB 이름>.filings` 폴더에 있다. SQLite 단독 복원 후 `/health`가 정상이어도 공시가 없으면 맞춤 목록과 기업 질문이 실패할 수 있다.

**준비** — 쓰기 작업과 공시 파일 정리를 멈춘다. 입력은 기존 v2~v4 DB 파일, 출력은 아직 존재하지 않는 폴더다. 출력 폴더의 부모는 미리 만든다. 새 폴더가 이미 있으면 빈 폴더라도 중단한다. DB와 공시를 별도 매체로 옮길 때는 백업 폴더 전체를 가져간다. 원문이 포함되므로 Git에 추가하지 않는다.

### 실습용 복원 확인

`backend`에서 아래 PowerShell을 실행한다. 합성 자료로 만든 CHIP 카드 한 건과 공시 문단 두 개를 사용한다. `data/demo.sqlite3`의 일반 뉴스 5건과 별개다. 원래 서버의 경로는 바뀌지 않는다.

```powershell
$root = Join-Path "data" ("restore-check-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $root | Out-Null
@"
import sys
from pathlib import Path
sys.path.insert(0, "tests")
from match_cases import make_db
from test_briefings import save_result
db = make_db(Path(sys.argv[1]))
save_result(db, parts=("risk-01", "business-01"))
"@ | uv run --frozen python - "$root"
if ($LASTEXITCODE -ne 0) { throw "시연 DB 생성 실패" }
uv run --frozen python -m app.filing_backup backup "$root/matches.sqlite3" "$root/backup" --demo --check rule CHIP
if ($LASTEXITCODE -ne 0) { throw "백업 실패" }
uv run --frozen python -m app.filing_backup restore "$root/backup/backup.sqlite3" "$root/recovered" --demo --check rule CHIP
if ($LASTEXITCODE -ne 0) { throw "복원 실패" }
Get-ChildItem -LiteralPath "$root/recovered"
```

- 두 명령에서 `evidence=2`를 확인한다. 검증된 결과는 `recovered/restored.sqlite3`와 `recovered/restored.sqlite3.filings`다. 백업 안에서는 각각 `backup.sqlite3`와 `backup.sqlite3.filings`다.
- 파일 검사는 SQLite 복사본에 등록된 **모든 문서 버전**을 기준으로 한다. 같은 해시의 파일은 한 번만 복사하고 미등록 파일은 제외한다. DB 무결성·외래 키, 문서 해시, 문단 형식을 검사한다. 문서가 없는 DB는 공시 폴더가 없어도 파일 검사가 가능하다.
- 선택 옵션 `--check 사건ID 티커`는 데모에서만 쓸 수 있다. 내부 HTTP 요청으로 `/briefings`와 `/ask`의 해당 사건·버전·기업, 답변 성공 및 두 출처의 순서와 내용을 대조한다. 다른 사건의 상태까지 보장하지 않는다. 카드가 없거나 출처가 다르면 실패한다. `--check`를 생략하면 `evidence=not_checked`가 표시된다.
- 실패하면 원본 DB와 같은 시점의 공시 폴더를 확인하고 손상되지 않은 세트로 다시 시도한다. 파일 검사와 요청한 질문 검사가 끝나야 결과 폴더가 나타난다. 기존 운영 DB에 덮어쓰지 않는다.

**실사용** — 위 명령의 경로를 실제 입력과 새 출력으로 바꾸고 `--demo`와 `--check rule CHIP`을 모두 뺀다. 복원본을 격리된 서버에 연결한 뒤 기존에 확인한 사건과 티커로 맞춤 카드와 질문을 다시 조회한다. 원본과 사건 버전, 기사 링크, 공시 버전·문단 ID가 일치하는지 확인하고 서버 전환 여부를 결정한다. 실사용 답변은 모델 연결이 필요하다. 이 도구는 Chroma 색인과 API 키를 복사하지 않는다. 저장된 근거 조회와 새 검색은 별도다. 새 검색에는 원래 임베딩 모델과 차원으로 색인을 재구성하고 검색 결과를 따로 점검한다.

[복원 시험](tests/test_filing_backup.py) · [실패·재검증 기록](../docs/개발기록.md#작업-e-검증)

## v1 업그레이드 전 백업과 복원

[작업 1.1](../docs/tasks-prd-관심기업브리핑.md) · [구현](app/snapshots.py) · [검증 기록](../docs/개발기록.md#작업-11-검증)

**백업과 복원 모두 새 파일을 만든다.** 기존 DB와 백업 파일을 그대로 보존한다. 아래 명령은 `backend` 폴더에서 기존 데모 DB를 대상으로 실행한다. 데모가 없다면 위의 예시 생성 명령을 먼저 실행한다. 실사용 DB를 다룰 때는 별도 경로를 정하고 `--demo`를 뺀다.

```powershell
$folder = Join-Path "data" ("rehearsal-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $folder | Out-Null
uv run python -m app.snapshots backup data/demo.sqlite3 "$folder/before.sqlite3" --demo
if ($LASTEXITCODE -ne 0) { throw "백업 실패" }
uv run python -m app.snapshots restore "$folder/before.sqlite3" "$folder/restored.sqlite3" --demo
if ($LASTEXITCODE -ne 0) { throw "복원 실패" }
```

1. 두 명령에서 `verified`, 모드, 테이블별 행 수(v1은 7개, v2~v4는 11개)를 확인한다. 입력 파일이 없으면 새 DB를 만들지 않고 실패한다. 대상 폴더는 미리 준비한다.
2. 한 시점의 확정된 내용만 SQLite 백업 API로 읽는다. 임시 복사본의 무결성·외래 키, 행 수, 현재 카드와 이력의 ID·버전이 일치해야 최종 파일을 만든다. WAL 파일을 수동으로 따로 복사할 필요가 없다.
3. 기존 대상이나 같은 이름의 `-wal`, `-shm`, `-journal`이 있으면 멈춘다. 실패 시 입력을 보존하고 원인을 확인한 뒤 다른 새 경로에서 다시 시도한다. 운영 중인 파일에 덮어쓰지 않는다.
4. 후속 업그레이드 시험은 `restored.sqlite3` 복원본만 대상으로 한다. 실패하면 원래 백업에서 다시 새 복원본을 만든다. 서버의 DB 연결 경로는 자동 전환되지 않는다.

Python에서는 `db.backup(새_경로)`가 테이블별 행 수를 반환하고 `Database.restore(백업_경로, 새_경로, demo=True)`가 검증된 새 DB를 반환한다. 비어 있지 않은 기존 DB는 앱 ID, 버전, 해당 버전의 테이블·뷰·트리거 정의와 모드를 확인한다. 수동으로 스키마를 변경한 파일은 거절될 수 있다. 백업과 복원은 입력의 SQLite 버전을 유지한다. Chroma 데이터는 포함하지 않는다.

## 복원한 파일을 v4로 전환

v2에서 문단 하나를 인용한 판정은 그대로 읽을 수 있다. 복수 근거는 순위를 알 수 없어 보류한다. v2에 새 복수 근거를 쓰려 하면 저장 전체를 취소한다. 새 판정 작업 전 복원본을 전환한다. **공시가 있다면** [공시 포함 백업과 복원](#공시-포함-백업과-복원)을 사용한다. 위 SQLite 단독 명령은 공시 폴더를 옮기지 않는다. 공시 포함 명령을 썼다면 아래 `$copy`를 실제 `restored.sqlite3` 경로로 지정한다.

[작업 1.2](../docs/개발기록.md#작업-12-검증) · [추가 SQL](migrations/002_companies.sql) · [관계와 제약](../docs/ERD.md)

위 두 명령이 성공한 뒤 같은 PowerShell에서 실행한다. `upgrade()`는 지정한 파일을 변경하므로 **새 복원본에만** 실행한다. 아래 예시는 데모용이다. 실사용 파일의 복원본은 모드를 `demo=False`로 맞춘다.

```powershell
$copy = Join-Path $folder 'restored.sqlite3'
if (!(Test-Path -LiteralPath $copy -PathType Leaf)) { throw "복원본 없음" }
uv run python -c "import sys; from app.db import Database; db=Database(sys.argv[1], demo=True); print('upgraded', db.upgrade())" $copy
if ($LASTEXITCODE -ne 0) { throw "전환 실패" }
```

- v1은 기업 관련 네 테이블을 추가하고 v2는 근거 순위와 개수를 추가한다. v3에서 [v4](migrations/004_excluded.sql)로 바꾸면 기사 ID와 기존 필드를 유지하면서 정상 제외 상태를 추가한다. 기사 테이블을 재구성하는 전환 전용 연결에서만 외래 키 동작을 잠시 끄고 커밋 전에 모든 참조를 검사한다. 모든 변경과 검증은 한 트랜잭션에서 진행한다. 무결성 검사와 외래 키 검사가 통과하면 `upgraded True`, v4 재실행은 `upgraded False`다.
- 기존 단일 근거는 1순위로 옮긴다. 여러 근거를 가진 기존 판정은 순위를 추측하지 않는다. 아래 조회로 현재 버전의 미확정 키를 확인하고 공시 파일과 검색 준비를 마친 뒤 [판정 작업](#판정-공유와-정정-처리)의 `ensure_match(db, event_id, revision, company_id, lookup=lookup, generate=generate, retry_unresolved=True)`를 각 키에 명시적으로 실행한다. 새 순위가 저장되면 같은 요청에서 모델을 다시 부르지 않는다.

```sql
SELECT DISTINCT m.event_id, m.revision, m.company_id
FROM event_companies m
JOIN events e ON e.id = m.event_id AND e.revision = m.revision
JOIN match_evidence r ON r.match_id = m.match_id
WHERE m.state = 'done' AND r.evidence_rank IS NULL
ORDER BY m.event_id, m.company_id
```

- 마이그레이션 도중 실패하면 변경을 취소한다. 원인을 확인하고 새 복원본에서 다시 실행한다. 앱 연결 경로와 백업은 자동으로 바뀌지 않는다. SQL 파일만 따로 실행하면 트랜잭션과 검증을 건너뛰게 된다.

## Chroma 연결

- `data/news.chroma`의 `chroma_chunks`는 질문 시 필요한 긴 공식 원문을 저장한다. Windows에서 한글 경로는 [default_folder](app/vectors.py)가 별도 위치를 고른다. 실제 경로는 `store.path`다. 색인이 없으면 다음 질문에서 해당 원문의 누락된 벡터를 준비한다.
- `data/news.knowledge.chroma`의 `company_knowledge`는 별도 공시 색인이다. 모델이나 차원이 바뀌면 기존 색인에 섞지 않는다. [공시 점검 및 복구](#64-공시-색인-점검과-복구)에서 문단 원본, 메타데이터와 벡터를 함께 점검한다.
- 이전 카드 벡터 실험의 `db.pending_index()`, `db.requeue_index()`, `store.search(kind="card", ...)`는 일반 사건 묶기의 선행 조건이 아니다. 현재 [사건 처리기](app/classify.py)는 SQLite의 지표·기간 및 후보 조회와 Gemma 판정을 쓴다.

## 이번 구현의 경계

[운영 관찰](../docs/검증결과.md#d1-운영-화면과-발표-기준)에서 현재 목록·출처·질문 동작을 확인했다. 장중 시간당 10건과 하루 100건의 신규 유효 사건 공급, 장시간 무중단 운영, 독립 정답을 기준으로 한 정확도는 입증하지 않았다. [실제 모델 실험](../docs/RNGD-2.5.md)과 모의 회귀 시험을 구분한다. API 키와 원문, DB, WAL, 백업은 커밋하지 않는다.

## 6.5-C 서비스 백업과 복원

서비스를 멈춘 뒤 같은 OS와 잠금 파일의 의존성을 사용한다. API·작업자·별도 SEC 갱신기·색인 작업이 모두 종료된 상태에서 backend 폴더를 기준으로 실행한다. 새 경로만 허용한다. Windows에서는 짧은 영문 경로를 사용한다. 아래는 예시다. 실험 DB에는 운영 경로 대신 실험 전용 폴더를 쓴다.

1. `uv run --frozen python -m app.service_snapshot backup data data/save-01` 실행 후 출력된 SHA-256 확인값을 백업과 별도로 보관한다. 예시 경로는 같은 디스크이므로 기기 손실 대비용은 별도 보호된 저장장치에 보관한다. 운영자 본인이 만든 신뢰할 수 있는 백업만 사용한다.
2. `uv run --frozen python -m app.service_snapshot restore data/save-01 data/recovered-01 --sha256 확인값`에서 확인값을 바꾼다. 새 폴더에서 SQLite·공시·추적·정정·격리·SEC·Chroma를 검사한다. 키와 개인 설정은 포함하지 않는다. 이어 묻기 확인용 `news.chat.sqlite3`도 들어가지 않으므로 복원한 뒤에는 이전 대화가 이어지지 않고 새 대화로 시작한다. 서비스가 자동 전환되지는 않는다.
3. `usage=blocked`는 정상이다. 원본 서비스의 가장 최근 장부와 외부 사용량이 확인됐을 때만 `uv run --frozen python -m app.service_snapshot reconcile data/recovered-01 --confirmed-current-ledger data/news.sqlite3`를 실행한다. 원본이 계속 정지돼 있어야 한다. 공통 요청 기록이 없거나 다른 기록이면 중지한다. 마지막 장부가 없거나 최신인지 불분명하면 호출을 보류한다. 확인 파일을 임의로 삭제하지 않는다.
4. 원본을 보존한 채 검증된 폴더 전체를 별도 설치본의 새 data 경로로 사용한다. DB 하나만 옮기면 공시와 호출 보호가 빠진다. [재기동 기록](../docs/검증결과.md#i4-실제-분석-중-종료와-재시작)과 별도로 복원 대상 경로에서 상태와 근거를 대조한다. 원문 검색 캐시와 언론 패널, 브라우저 저장 자료도 복원 대상에서 빠진다. 10개사 공시·색인 완성 뒤 사용하는 절차이며 기존 SQLite 단독 도구와 구분한다.

실행기 공시 상태는 현재 작업자의 마지막 SEC 점검과 색인 점검으로 결정한다. 최근 100회 작업 내역이 바뀌어도 각 결과와 시각은 worker.json의 `filing_checks`에 따로 남는다. 시작 직후에는 미확인, 공시 색인이 덜 준비됐으면 부분, SEC에서 전체 대상을 확인하지 못하면 확인 실패를 표시한다. 10개사 모두 양쪽 검사를 통과하면 정상으로 표시한다. 이전 작업자의 기록은 새 작업자의 성공 근거로 쓰지 않는다.

실행 시 SEC 목록과 저장된 원문을 확인한다. 목록이 누락되면 남아 있는 진행 기록을 먼저 검사하고 필요한 경우 SEC에서 기존 공시의 주소와 접수 시각을 대조한다. 원문이 누락되거나 해시가 다르면 그 파일만 다시 요청한다. 기존 공시 검색이 가능해도 원문 복구 전에는 갱신과 백업이 불완전할 수 있다. SEC 정기 확인 시 다시 시도한다. 정상 벡터는 재임베딩하지 않는다.

디스크 여유 2GiB 미만 경고, 512MiB 미만 신규 DB 쓰기와 작업자 주기 중지. `uv run --frozen python -m app.service_snapshot logs data`는 diagnostics 안에서 이름의 날짜와 최종 수정일이 모두 30일을 넘긴 worker-YYYY-MM-DD.log만 나열한다. 승인한 정리 때만 `--apply`를 붙인다. 기존 worker.json, 실험 보고서, 백업과 근거 파일은 자동으로 지우지 않는다.
