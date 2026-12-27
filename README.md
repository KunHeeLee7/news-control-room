# 관심 기업 맞춤 브리핑

미국 경제 뉴스에 기업 이름이 없어도 내 관심 기업과 연결되는 이유를 찾습니다. 뉴스 원문과 그때 공개돼 있던 기업 공시를 함께 보여 주고, 두 자료로 알 수 없는 점도 알려 주는 것이 목표입니다.

**[팀 실행 안내](docs/인계리허설.md)** · [기획서](docs/prd-관심기업브리핑.md) · **[주말 작업 체크리스트](docs/tasks-prd-관심기업브리핑.md)** · **[개발 기록과 진행 상황](docs/개발기록.md)** · [문서와 그림](docs/README.md)

## 이 뉴스가 왜 내 목록에 떴을까?

아래는 2023년 미국의 반도체 수출 통제 발표를 재현한 **목표 화면**입니다. 엔비디아의 기존 공시에서 수출 허가와 관련된 제품을 찾아 그 이유를 설명합니다. 새 규제가 개별 제품에 적용되는지와 매출 영향은 따로 확인할 사항으로 남깁니다.

[![엔비디아 관심 기업 목록, 사건과 연결된 이유, 정책 발표와 기업 공시의 근거](docs/diagrams/화면설계_전체.png)](docs/diagrams/화면설계_전체.png)

[사례의 두 원문과 질문 예시](docs/prd-관심기업브리핑.md#시연-원문)

## 어디까지 만들었나

| 영역 | 확인한 상태 |
|---|---|
| 화면 | React와 FastAPI를 연결했습니다. [Chrome 시연](docs/브라우저검증-5.7-D.md)에서 기업 선택·두 출처·이어 묻기·장애 복구와 창 크기 12개를 확인했습니다. |
| 저장과 검색 | SQLite v1은 7개, v2~v4는 11개 테이블입니다. 새 DB는 v4이며, v3부터 [대표 공시 문단의 순위](backend/README.md#대표-공시-근거)도 저장합니다. 공시 전용 Chroma 검색을 기존 기사·카드 실험과 분리했습니다. 엔비디아 공시 289개 문단으로 [고정 벡터 검색](backend/README.md#공시-전용-검색)과 [실제 RNGD 검색](docs/RNGD-2.5.md)을 확인했습니다. |
| 기존 실험 | 12월 24일에 뉴스 70건으로 RNGD를 시험했습니다. [실험 기록](docs/검증결과.md) |
| 서버 | FastAPI로 서버 상태, 일반 목록, 새 소식, 개별 카드와 [관심 기업별 브리핑](backend/README.md#관심-기업-조회-api)을 조회할 수 있습니다. [예시 5건으로 실행하기](backend/README.md) |
| 기업 관련성 | [고정 응답 시연](backend/README.md#기업-관련성-판정-시연)으로 직접·간접·무관 판정과 근거 부족·조회 실패를 구분했습니다. [두 출처 검증과 저장](backend/README.md#두-출처-검증과-저장), [판정 공유와 정정 처리](backend/README.md#판정-공유와-정정-처리)를 임시 SQLite에서 확인했습니다. 기업 목록과 맞춤 카드는 저장된 결과를 조회합니다. [실제 모델 시연 3건](docs/RNGD-2.5.md#5판-실측)은 개발 사례입니다. |
| 질문 | [질문 API](backend/README.md#질문-api-확인)는 전체·개별 사건·기업 질문을 구분합니다. 임시 서버에서는 고정 답변에 `[예시]`를 표시합니다. [Gemma 질문 실험](docs/개발기록.md#작업-514-gemma-질문-검증)에서 기업 질문 3건과 서버 정책 차단 1건을 확인했습니다. |
| 기사 처리 | [한 건 처리기](backend/README.md#54-b-기사-한-건-처리)는 대기 기사 분류, 정상 제외, 카드 검증과 저장, 관심 기업 재판정을 연결합니다. SQLite v4와 로컬 Chroma에서 합성 자료로 검증했습니다. |
| 실제 연동 | [공식 문서 한 건으로 진행한 Chrome 질문 시연](docs/실제연동-5.7-E.md)은 판정 6판입니다. 이후 [개발용 비교](docs/공시판정-5.6-B.1.md)에서 7판을 채택했습니다. [시연 순서와 수치별 한계](docs/검증결과.md#58-최종-시연과-발표-검수) |
| 남은 검증 | 다른 팀원의 새 환경 재현, 정기 수집과 실제 모델을 연결한 전체 실행, [기업 30쌍과 사건 30건 평가](docs/검증결과.md#52-비교-방법)가 남아 있습니다. |

## 뉴스와 기업 공시는 어떻게 연결될까?

목표 구조에서는 **SQLite**에 사건을 먼저 저장합니다. 일반 브리핑은 공시 검색을 기다리지 않습니다. **Chroma**에는 기업 공시 문단을 색인합니다. 새 사건은 검색할 때만 벡터로 바꾸고, 사건과 공시를 대조한 결과를 기업별로 공유합니다.

<a href="docs/diagrams/NewsControlRoom_Overview.png"><img src="docs/diagrams/NewsControlRoom_Overview.png" width="690" alt="일반 브리핑과 공시 기반 맞춤 브리핑의 처리 순서"></a>

[흐름도 PDF 5쪽](docs/diagrams/NewsControlRoom_Flows.pdf) · [데이터 설계 PDF 3쪽](docs/diagrams/NewsControlRoom_DB_Atlas.pdf) · [흐름도 PNG 5장](docs/diagrams/NewsControlRoom_Diagrams.zip?raw=true)

## 실행

**처음 실행한다면 [키 없이 통합 화면 열기](docs/인계리허설.md#2-git만으로-먼저-확인)**에서 합성 기업과 장애 복구를 확인하세요. 엔비디아를 선택하고 두 출처로 질문하는 [8012번 시연](backend/README.md#관심-기업-통합-시연)에는 별도로 검증한 공시 문단이 필요합니다.

아래 명령은 일반 뉴스 5건을 보여 주는 [React 예시 화면](http://127.0.0.1:5173)을 실행합니다. Node.js 24에서 확인했으며 서버나 API 키 없이 실행됩니다.

```bash
cd frontend
npm ci --ignore-scripts --no-audit --no-fund
npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

[프론트엔드 안내](frontend/README.md) · [백엔드와 DB 테스트](backend/README.md)

## 개발 방법 (3-file system)

팀 관제탑 · 가천대학교 온디바이스 AI · Furiosa RNGD 기반 RAG 미니 프로젝트

| 단계 | AI가 읽을 지침 | 이번 기능의 결과물과 확인 시점 |
|---|---|---|
| 1. 요구사항 정리 | [create-prd.md](ai-dev-tasks/create-prd.md) | [기능 PRD](docs/prd-관심기업브리핑.md)에서 사용자 문제와 성공 기준을 확인합니다. |
| 2. 작업 분해 | [generate-tasks.md](ai-dev-tasks/generate-tasks.md) | 상위 작업을 검토하고 Go 이후 [하위 작업과 검증 기준](docs/tasks-prd-관심기업브리핑.md)을 작성합니다. |
| 3. 단계별 실행 | [process-task-list.md](ai-dev-tasks/process-task-list.md) | 승인된 하위 작업 하나를 진행합니다. [개발 기록](docs/개발기록.md)에 실제 결과를 남기고 확인을 받은 뒤 체크하고 커밋합니다. |

첫 시연은 엔비디아 한 곳으로 준비합니다. 월요일에는 실제 모델을 연결한 부분과 예시 응답을 사용한 부분을 나누어 인계합니다.

[공통 작업 지침](AGENTS.md) · RNGD 키는 서버에서만 관리합니다. 비밀 키와 DB, 수집한 원문은 커밋하지 않습니다.
