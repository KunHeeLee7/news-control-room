# 경제 뉴스 관제실

[시스템 구성도](docs/diagrams/NewsControlRoom_System.png) · [서비스 열기](https://news-control-room.vercel.app/) · [로컬 설치](docs/실행안내.md) · [문서와 그림](docs/README.md) · [배포 안내](docs/deploy/실행안내.md) · [개발 기록](docs/개발기록.md)

미국 경제 발표와 내 관심 기업이 어떤 관계인지 한국어로 확인합니다. **관심 기업 → 기업 선택 → 관련 소식**에서 연결 이유와 아직 확인되지 않은 점을 읽고, 발표 원문과 기업 연차보고서를 열어 대조할 수 있습니다. 매매 추천이나 주가 예측은 제공하지 않습니다.

미국 기업 10곳을 지원합니다. AAPL · AMD · AMZN · AVGO · GOOGL · META · MSFT · NFLX · NVDA · TSLA

## 관심 기업과 전체 소식에서 확인할 수 있는 것

**관심 기업**에서 회사를 고르면 관련 소식과 연결 이유가 보입니다. **전체 소식 → 새 소식**에서는 공식 소식 아래에 언론 보도가 따로 나옵니다. 12월 30일 15시 16분(한국 시각)에 확인한 애플 목록에는 연방공개시장위원회 성명이, 언론 보도에는 Capital Data Wire 기사 두 건이 보였습니다. 목록은 수집 시점과 읽음 상태에 따라 달라집니다.

[현재 화면 구성](docs/diagrams/화면설계_전체.png) · [화면별 확인 결과](docs/파일대조-1230.md)

<details>
<summary>12월 29일 화면 예시 4장 · 미·베트남 무역 협정이 애플과 어떤 관련이 있을까?</summary>


당시 애플 공시에는 베트남에 제조 파트너가 있다고 나옵니다. 이 단서로 공급망과의 **간접 관련성**을 설명할 수 있습니다. 협정으로 실제 이익이 얼마나 늘었는지는 두 자료만으로 알 수 없습니다.

[![애플 관련성 설명과 백악관 발표·기업 공시](docs/images/화면_기업별소식.png)](docs/images/화면_기업별소식.png)

| 관심 기업 | 전체 소식 · RSS 추가 전 | 기업 채팅 |
|---|---|---|
| [![관심 기업 네 곳의 최근 소식](docs/images/화면_관심기업.png)](docs/images/화면_관심기업.png) | [![공식 카드와 관련 기업](docs/images/화면_전체소식.png)](docs/images/화면_전체소식.png) | [![애플 채팅방](docs/images/화면_기업채팅.png)](docs/images/화면_기업채팅.png) |

위 네 장은 12월 29일에 기록한 화면입니다. 당시 전체 소식 화면에는 언론 보도 목록이 없었습니다.

</details>

## 어떤 자료가 AI에 들어가나

| 들어오는 자료 | 처리와 표시 | 기업 판정·질문에서 쓰는 범위 |
|---|---|---|
| 연준·노동부·미 에너지정보청·백악관의 피드 5개, SEC 8-K·8-K/A | 같은 사건의 발표를 묶고 한국어 카드와 이력을 만듭니다. | 사건과 원문을 사용합니다. 기업이 직접 낸 공시는 회사 번호로도 표시합니다. |
| SEC 연차보고서 10-K와 정정 자료 | 사업 내용과 위험 요인을 문단별로 검색합니다. | 사건에 연결할 때는 그때까지 공개된 자료만 사용합니다. 기업 전체 질문은 질문 시점의 자료도 찾습니다. |
| Capital Data Wire, Insurance Journal, Claims Journal | **전체 소식 → 새 소식 → 언론 보도**에서 최근 24시간의 영문 제목과 원문 링크를 묶어 보여 줍니다. | 별도 목록입니다. 이 세 매체의 기사는 공식 카드 생성, AI 기업 분류, 번역, 채팅에 보내지 않습니다. |

[뉴스와 공시의 처리 흐름](docs/로직흐름도.md) · [화면별 API](docs/API명세서.md) · [세 매체 운영 조건](docs/deploy/실행안내.md#rss-84-홈페이지-인계)

## 어디까지 만들었나

아래 수치는 위의 15시 16분 확인보다 앞선 [12월 30일 운영 화면 관찰](docs/검증결과.md#d1-운영-화면과-발표-기준) 당시 값입니다. 관찰 당시의 비교 기준은 `abe1984`입니다. 이후 [기간 검색 수정](docs/검증결과.md#d2-최종-코드-대조)과 [공식 소식 우선 표시 및 배포 순서](docs/검증결과.md#d3-시스템-구성과-전체-파일-대조)를 코드에서 확인했습니다. 실제 운영 중인 화면과 서버의 버전은 각 배포 기록에서 확인하세요.

| 화면 | 동작과 확인 범위 |
|---|---|
| 전체 소식 | 공공기관 발표 5개 피드와 10개 기업의 SEC 수시공시를 수집합니다. 일반 목록에는 중요도 3 이상인 카드 60건이 보였습니다. 주요 소식 29건도 이 안에 포함됩니다. |
| 전체 소식 → 새 소식 → 언론 보도 | [RSS 세 매체](docs/deploy/실행안내.md#rss-84-홈페이지-인계)의 원제·출처·발행 시각·원문 링크를 표시합니다. 최근 24시간의 기사 34건을 33묶음으로 보여 줬습니다. 이 목록의 기사는 기업 판정·번역·질문에 쓰지 않습니다. |
| 관심 기업 | 미국 기업 10곳을 지원합니다. 원문과 연차공시를 대조한 결과 14개 사건에 직접 11쌍과 간접 14쌍이 연결됐습니다. 회사 발표 5건과 중복 1건을 반영한 기업별 화면의 합계는 29건입니다. 일부 판정은 미완료 상태였습니다. |
| 질문 | 전체·기업·소식별로 [근거를 검색](backend/README.md#질문마다-자료-찾기)합니다. 공시를 인용해도 조건을 잘못 설명할 수 있어 원문 확인이 필요합니다. 일반 지식 답변과 근거 부족 안내는 구분합니다. |
| 미확인 목표 | 장중 시간당 신규 유효 뉴스 10건과 뉴욕 기준 하루 100건은 연속 관측이 필요합니다. [기업 30쌍과 사건 30건](docs/원문검토-5.6-C.1.md)의 정식 평가도 남았습니다. 노출 건수만으로 모델의 정확도를 알 수 없습니다. |

## 서비스는 어디서 실행될까?

[![브라우저·Vercel·Tailscale Funnel·Mac Studio·RNGD 연결과 별도 RSS 목록](docs/diagrams/NewsControlRoom_System.png)](docs/diagrams/NewsControlRoom_System.png)

브라우저가 Vercel에서 React 화면을 받아 실행합니다. 소식 조회와 질문은 Tailscale Funnel을 거쳐 Mac Studio의 FastAPI로 보냅니다. 서버의 수집 작업자와 질문 처리기가 외부 RNGD API를 호출합니다. 브라우저를 닫아도 서버가 동작하는 동안 수집은 계속됩니다. [배포 환경과 실행 방법](docs/deploy/실행안내.md)

## 뉴스와 기업 공시는 어떻게 연결될까?

[![공식 사건과 연차공시, 별도 언론 소식이 화면에 도착하는 경로](docs/diagrams/NewsControlRoom_Overview.png)](docs/diagrams/NewsControlRoom_Overview.png)

**사건 처리**　[SQLite](docs/ERD.md)에서 기관·지표·기간으로 기존 사건을 찾습니다. 일반 카드를 먼저 저장한 뒤 사건 버전과 기업별로 판정을 공유합니다. 일반 목록은 중요도 3점부터, 맞춤 목록은 두 출처가 확인되면 1~2점도 볼 수 있습니다. ‘회사 발표’는 원문의 기업 번호로도 표시되므로 직접·간접 판정 건수와 겹칠 수 있습니다.

**RNGD와 검색**　[Qwen3-Embedding-8B](backend/app/rngd_experiment.py)가 4,096차원 벡터를 만들고 Gemma 4 31B가 사건 분류·요약·관련성 판정·답변을 맡습니다. Chroma에서 공시와 긴 공식 원문의 문단을 서로 분리하고, 여러 뉴스를 비교할 때 제목·요약 벡터는 서버 메모리에만 둡니다. [실제 공시 색인 결과](docs/검증결과.md#63-최신-유효-공시와-색인) · [12월 29일 RNGD 직접 서빙과 모델 비교](https://github.com/KunHeeLee7/rngd-inference-lab)

**질문**　전체, 기업, 소식, 기업과 소식을 함께 고른 네 범위를 구분합니다. 전체 채팅은 기본적으로 최신 200건을 검색하고, 날짜가 있으면 해당 기간의 후보도 조회합니다. 질문마다 최대 8건을 골라 답변에 활용합니다. 인용한 자료, 일반 지식, 앞 대화, 근거 부족은 [응답의 `basis`](docs/API명세서.md#4-질문-post-ask)로 구분합니다.

[흐름도 PDF 5쪽](docs/diagrams/NewsControlRoom_Flows.pdf) · [데이터 설계 PDF 3쪽](docs/diagrams/NewsControlRoom_DB_Atlas.pdf) · [흐름도 PNG 5장](docs/diagrams/NewsControlRoom_Diagrams.zip?raw=true)

## 실행

| 목적 | 시작 방법 | 알아둘 점 |
|---|---|---|
| 바로 사용 | [운영 홈페이지](https://news-control-room.vercel.app/) | 개인 키가 필요 없습니다. 중앙 서버의 카드와 분석 결과를 공유하고 선택·읽음·대화는 브라우저별로 관리합니다. |
| 내 PC에서 수집·질문 | 저장소 루트에서 `uv run start.py` | Git·uv·Node.js 24 권장. 최초 실행에서 RNGD 키와 SEC 연락 이메일을 확인합니다. 서버와 작업자를 함께 켜고 별도 DB를 만듭니다. [설치와 재시작](docs/실행안내.md) |
| 예시 화면만 확인 | `frontend`에서 `npm ci` 후 `npm run dev` | `VITE_API_URL`을 비운 상태로 실행합니다. 예시 데이터이며 서버·키가 필요 없습니다. [화면 실행](frontend/README.md) |
| 키 없이 API 확인 | `backend`에서 `uv run --frozen uvicorn app.main:create_demo_app --factory --host 127.0.0.1 --port 8000` | 임시 DB에 일반 소식 5건을 넣습니다. 기업 2곳을 쓰는 [합성 예시](backend/README.md#관심-기업-조회-api)는 별도입니다. |

로컬 통합 실행에서 언론 목록은 기본으로 꺼져 있습니다. [로컬 RSS 실행](docs/실행안내.md#로컬에서-언론-보도-확인)에서 전체 앱과 언론 목록만 확인하는 미리보기를 구분합니다. [키 설정](backend/README.md#키-최초-설정과-재사용) · [데이터 백업](backend/README.md#65-c-서비스-백업과-복원)

## 저장소 구성

| 경로 | 역할 |
|---|---|
| [start.py](start.py) | 로컬 설치와 화면 빌드 후 통합 실행기 시작 |
| [backend/app](backend/app) · [migrations](backend/migrations) · [tests](backend/tests) | FastAPI, 수집·분석 작업자, 모델과 저장소, SQL 버전 및 회귀 시험 |
| [frontend/src](frontend/src) | React 화면, API 요청과 예시 자료, 화면 이동·읽음·채팅 상태 및 테스트 |
| [deploy](deploy) · [CI](.github/workflows/ci.yml) | 서버 컨테이너와 운영 절차, 검사, Vercel 화면 배포와 서버 이미지 발행 |
| [docs](docs/README.md) · [ai-dev-tasks](ai-dev-tasks) | 현재 명세, 단계별 결정·검증 기록, 그림, 실험 검산 도구와 작업 지침 |

## 브랜치 운영

| 작업 | 시작점 | 병합 대상 | 확인할 내용 |
|---|---|---|---|
| 새 기능·수정 | 최신 `develop`에서 `feature/<작업명>` 생성 | `develop` | 변경 범위, 테스트 결과, 남은 문제, API·DB 호환성 |
| 배포 버전 확정 | 검증한 `develop` 커밋 | `main` | 배포 대상 커밋, 통합 시험, 설정·데이터 변경과 복구 방법 |

`integration/minho-frontend`는 전환 전 기록과 진행 중인 작업을 보존하는 브랜치입니다. 기존 작업을 마무리할 때는 최신 `develop`에서 기능 브랜치를 만들고 그 작업의 변경만 가져와 다시 검증하세요. 이미 반영된 리디자인을 다시 병합할 필요가 없습니다.

### 새 기능 시작하기

아래 예시의 `news-search`를 실제 작업명으로 바꾸세요. 먼저 `git status --short --branch`로 다른 작업의 변경이 섞이지 않았는지 확인합니다.

```powershell
git fetch origin
git switch --no-track -c feature/news-search origin/develop
```

1. [3-file system](#개발-방법-3-file-system)에 따라 담당 범위와 검증 기준을 적고, 기능 브랜치에서 구현하고 확인합니다.
2. 변경 파일을 골라 승인된 범위만 커밋합니다. 공유할 때 `git push -u origin feature/news-search`로 해당 브랜치만 게시합니다.
3. GitHub에서 **base를 develop**, **compare를 feature/news-search**로 지정합니다. 변경점과 시험 결과를 검토하고 병합합니다. 병합 대상에 다른 변경이 들어오면 최신 상태에서 충돌과 영향을 다시 확인합니다.

### 배포 준비하기

배포 후보를 정하면 **base를 main**, **compare를 develop**으로 지정합니다. 검증이 끝난 커밋과 실제 병합할 커밋이 같은지 확인합니다. 두 브랜치의 이력을 이어 가기 위해 배포 병합은 merge commit을 권장합니다. `main`에는 직접 기능을 올리지 않습니다.

[CI](.github/workflows/ci.yml)는 PR과 `develop`·`main` 푸시에서 백엔드와 화면을 검사합니다. **`main` 푸시에서는 두 검사 통과 후 Vercel 운영 화면을 배포하고, 화면 배포가 성공하면 서버 이미지를 발행합니다.** 문서만 바뀌어도 같은 절차가 실행됩니다. Mac Studio에서 [자동 배포](docs/deploy/실행안내.md#자동-배포)를 켜 두면 5분마다 이미지를 확인합니다. 이미지 발행과 실제 서버 전환은 별개입니다. 운영 화면과 API의 버전을 각각 확인하세요.

## 개발 방법 (3-file system)

팀 관제탑 · 가천대학교 온디바이스 AI · Furiosa RNGD 기반 RAG 미니 프로젝트

| 단계 | AI가 읽을 지침 | 이번 기능의 결과물과 확인 시점 |
|---|---|---|
| 1. 요구사항 정리 | [create-prd.md](ai-dev-tasks/create-prd.md) | [기능 PRD](docs/prd-관심기업브리핑.md)에서 사용자 문제와 성공 기준을 확인합니다. |
| 2. 작업 분해 | [generate-tasks.md](ai-dev-tasks/generate-tasks.md) | 상위 작업을 검토하고 Go 이후 [하위 작업과 검증 기준](docs/tasks-prd-관심기업브리핑.md)을 작성합니다. |
| 3. 단계별 실행 | [process-task-list.md](ai-dev-tasks/process-task-list.md) | 승인된 하위 작업 하나를 진행합니다. [개발 기록](docs/개발기록.md)에 실제 결과를 남기고 확인을 받은 뒤 체크하고 커밋합니다. |

실제 서비스는 기업 10곳의 공시와 실제 모델을 사용합니다. 예시 화면과 시연 서버의 고정 답변은 실제 모델 답변과 구분해서 설명합니다.

[공통 작업 지침](AGENTS.md) · RNGD 키는 서버에서만 관리합니다. 비밀 키와 DB, 수집한 원문은 커밋하지 않습니다.
