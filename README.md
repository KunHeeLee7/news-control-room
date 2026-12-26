# 24시간 경제 뉴스 관제실

밤사이 미국 경제 뉴스를 사건별로 묶어 한국어로 보여 줍니다. 관심 기업을 고르면 **기사 제목에 회사 이름이 없어도 왜 관련 있는지** 사건 원문과 기업 공시를 나란히 보며 확인할 수 있도록 설계했습니다.

[관심 기업 기획서](docs/prd-관심기업브리핑.md) · [상위 작업 검토](docs/tasks-prd-관심기업브리핑.md) · [설계 자료 모음](docs/README.md) · [그림 8장](docs/diagrams/README.md)

## 이 뉴스가 왜 내 목록에 떴을까?

아래는 2023년 미국의 반도체 수출 통제 발표를 재현한 **목표 화면**입니다. 엔비디아의 기존 공시에서 수출 허가와 관련된 제품을 찾아 그 이유를 설명합니다. 새 규제가 개별 제품에 적용되는지와 매출 영향은 따로 확인할 사항으로 남깁니다.

[![엔비디아 관심 기업 목록, 사건과 연결된 이유, 정책 발표와 기업 공시의 근거](docs/화면설계_전체.png)](docs/화면설계_전체.png)

[사례의 두 원문과 질문 예시](docs/화면설계.md) · [현재 React 예시 화면](docs/화면설계_기존.png) · [기존 시연 HTML](docs/화면설계.html?raw=true)

## 어디까지 만들었나

| 영역 | 확인한 상태 |
|---|---|
| 화면 | React와 Vite로 브리핑·상세·채팅 시안을 만들었습니다. 예시 소식 5건으로 동작합니다. |
| 저장과 검색 | SQLite 7개 테이블과 Chroma의 기사·카드 저장 및 검색 모듈이 있습니다. [실행 방법](backend/README.md) |
| 기존 실험 | 12월 24일에 뉴스 70건으로 RNGD를 시험했습니다. [실험 기록](docs/검증결과.md) |
| 설계 단계 | 자동 수집과 FastAPI 연동, 관심 기업 선택, 공시 검색과 두 근거 표시, 새 평가 30쌍은 구현·검증 전입니다. |

## 뉴스와 기업 공시는 어떻게 연결될까?

**SQLite**에 사건을 먼저 저장합니다. 일반 브리핑은 공시 검색을 기다리지 않습니다. **Chroma**에는 기업 공시 문단을 색인합니다. 새 사건은 검색할 때만 벡터로 바꾸고, 사건과 공시를 대조한 결과를 기업별로 공유합니다.

<a href="docs/diagrams/NewsControlRoom_Overview.png"><img src="docs/diagrams/NewsControlRoom_Overview.png" width="690" alt="일반 브리핑과 공시 기반 맞춤 브리핑의 처리 순서"></a>

[흐름도 PDF 5쪽](docs/diagrams/NewsControlRoom_Flows.pdf) · [데이터 설계 PDF 3쪽](docs/diagrams/NewsControlRoom_DB_Atlas.pdf) · [흐름도 PNG 5장](docs/diagrams/NewsControlRoom_Diagrams.zip?raw=true)

## 실행

Node.js 22 이상에서 아래 명령을 실행하고 [로컬 화면](http://localhost:5173)을 엽니다. 현재 화면은 서버나 API 키 없이 실행됩니다.

```bash
cd frontend
npm install
npm run dev
```

[프론트엔드 안내](frontend/README.md) · [백엔드와 DB 테스트](backend/README.md)

## 개발 방법 (3-file system)

팀 관제탑 · 가천대학교 온디바이스 AI · Furiosa RNGD 기반 RAG 미니 프로젝트

| 단계 | AI가 읽을 지침 | 이번 기능의 결과물과 확인 시점 |
|---|---|---|
| 1. 요구사항 정리 | [create-prd.md](ai-dev-tasks/create-prd.md) | [기능 PRD](docs/prd-관심기업브리핑.md)에서 사용자 문제와 성공 기준을 확인합니다. |
| 2. 작업 분해 | [generate-tasks.md](ai-dev-tasks/generate-tasks.md) | [상위 작업 목록](docs/tasks-prd-관심기업브리핑.md)을 먼저 검토합니다. Go 승인 후에만 하위 작업을 작성합니다. |
| 3. 단계별 실행 | [process-task-list.md](ai-dev-tasks/process-task-list.md) | 승인받은 하위 작업 하나를 구현하고 검증합니다. 사람의 확인 후 체크하고 커밋합니다. |

**현재는 2단계 상위 작업 검토 중입니다.** 기존 [일반 뉴스 작업 목록](docs/tasks-prd-경제뉴스관제실.md)은 진행 기록으로 유지합니다. 관심 기업 기능은 전용 목록을 따릅니다.

> AI에게 전달할 문장 — AGENTS.md와 관심 기업 PRD, 전용 작업 목록을 읽고 상위 작업의 빠진 요구사항과 충돌만 확인해 줘. 하위 작업 작성과 구현은 승인 전까지 기다려 줘.

[공통 작업 지침](AGENTS.md) · RNGD 키는 서버의 `.env`에서만 관리합니다. 실제 DB와 원문 덤프는 Git에 올리지 않습니다.
