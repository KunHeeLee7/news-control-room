# 24시간 경제 뉴스 관제실

미국 경제 뉴스를 하루 종일 확인해 사건별로 묶고, 중요한 것만 골라 한국어로 알려주는 서비스. 팀 관제탑의 온디바이스AI 수업 프로젝트로, Furiosa RNGD(NPU)의 언어 모델을 쓴다.

**[구조도 8장 보기](docs/diagrams/)** · [전체 흐름도 PDF](docs/diagrams/NewsControlRoom_Flows.pdf) · [DB 구조도 PDF](docs/diagrams/NewsControlRoom_DB_Atlas.pdf) · [흐름도 PNG 5장 다운로드](docs/diagrams/NewsControlRoom_Diagrams.zip?raw=true)

![화면](docs/화면설계_전체.png)

## 지금 상태

| 부분 | 상태 |
|---|---|
| 화면 (React + Vite) | 완료. 예시 소식 5개로 움직인다. |
| 기획서, API 명세서, ERD, 흐름도 | 완료. **[제안]** 값은 팀 확인 전 |
| RNGD 모델 | 실제 뉴스 70개로 시험함. [검증 결과](docs/검증결과.md) |
| [DB](backend/README.md) | SQLite 저장·조회, 시연 DB, Chroma 벡터 저장·검색 구현. 실제 임베딩과 화면 연결은 예정 |
| 서버 (FastAPI), 자동 수집 | 아직 없음 |

## 전체 프로그램 흐름도

위쪽은 미국 경제 뉴스가 한국어 사건 카드로 바뀌는 과정이다. 아래쪽은 사용자가 질문하면 관련 자료를 찾아 원문 링크와 함께 답하는 과정이다.

민트색 점은 구현된 기능, 보라색은 화면 시안, 노란색은 연동할 기능을 뜻한다. 그림을 누르면 확대해서 볼 수 있다.

<a href="docs/diagrams/NewsControlRoom_Overview.png"><img src="docs/diagrams/NewsControlRoom_Overview.png" width="540" alt="미국 공식 발표와 기사 수집부터 SQLite 저장, AI 사건 분류, Chroma 검색, 브리핑과 질문 답변까지의 흐름"></a>

[단계별 그림과 DB 검증 결과](docs/diagrams/) · [DB 테이블 관계도](docs/diagrams/NewsControlRoom_ERD.png) · [최신 처리 규칙](docs/로직흐름도.md)

## 실행

Node.js 22 이상이 필요하다.

```bash
cd frontend
npm install
npm run dev
```

http://localhost:5173 에 접속한다.

## 문서

- [기획서](docs/prd-경제뉴스관제실.md)
- [작업 목록](docs/tasks-prd-경제뉴스관제실.md)
- [API 명세서](docs/API명세서.md)
- [ERD](docs/ERD.md)
- [로직 흐름도](docs/로직흐름도.md)
- [검증 결과](docs/검증결과.md)
- `docs/images/`: 흐름도와 ERD 그림 (발표 자료용)
- [화면 코드 설명](frontend/README.md)

`docs/화면설계.html`은 화면을 파일 하나로 합친 것이다. 내려받아 브라우저로 열면 된다. 화면을 고칠 때는 `frontend/src`를 고친다.

## 개발 방법 (3-file system)

AI에게 한 번에 작업 하나만 맡기고, 사람이 확인한 뒤 다음으로 넘어간다.

| 단계 | AI에게 줄 지시서 | 결과물 |
|---|---|---|
| 1. 요구사항 정리 | [create-prd.md](ai-dev-tasks/create-prd.md) | [기획서](docs/prd-경제뉴스관제실.md) (완료) |
| 2. 작업 분해 | [generate-tasks.md](ai-dev-tasks/generate-tasks.md) | [작업 목록](docs/tasks-prd-경제뉴스관제실.md) (팀 확인 전) |
| 3. 단계별 실행 | [process-task-list.md](ai-dev-tasks/process-task-list.md) | 완료 체크, 커밋 |

개발을 시작할 때는 AI에게 이렇게 말한다.

> `ai-dev-tasks/process-task-list.md`의 규칙대로 `docs/tasks-prd-경제뉴스관제실.md`의 다음 작업을 해줘.

## 주의

RNGD API 키는 `.env`에만 두고 올리지 않는다.
