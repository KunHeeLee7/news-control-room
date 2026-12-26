# 경제 뉴스 관제실 프론트엔드

React와 Vite로 만든 [관심 기업 화면](../docs/prd-관심기업브리핑.md#6-화면과-시연)이다. 전체 뉴스와 맞춤 목록에서 사건을 열고, 기업별로 발표·공시를 확인하거나 질문할 수 있다.

## 실행

PowerShell에서 `frontend`로 이동해 `npm.cmd ci`를 실행한다. 아래 두 방식 중 하나를 고른다. 모드를 바꾸면 기존 개발 서버를 종료하고 다시 시작한다. 배포 파일은 환경변수를 바꾼 뒤 다시 빌드한다.

**예시 화면** · 서버 없이 예시 배지와 시계가 표시된다. 별도 Vite 환경 파일에도 주소가 없어야 한다.

```powershell
$env:VITE_API_URL = $null
npm.cmd run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

**FastAPI 화면** · 다른 터미널에서 [합성 기업 서버](../backend/README.md#관심-기업-조회-api)를 시작한다. 8011은 CHIP과 CARS, [8012 시연](../docs/인계리허설.md)은 사전 준비한 NVDA 공시와 고정 답변을 사용한다. 8012를 쓰려면 아래 포트만 바꾼다.

```powershell
$env:VITE_API_URL = 'http://127.0.0.1:8011'
npm.cmd run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

[화면 열기](http://127.0.0.1:5173) · 서버 모드에서 서버를 중지하고 새로고침하면 오류 안내가 나와야 한다. 예시 뉴스로 바뀌면 실행 환경과 빌드 주소를 확인한다. 서버를 다시 켠 뒤 재시도한다. 브라우저에 전달되는 `VITE_*` 변수에는 키를 넣지 않는다.

검사는 `npm.cmd test`, `npm.cmd run lint`, `npm.cmd run build` 순서로 진행한다.

## 폴더

| 위치 | 하는 일 |
|---|---|
| `src/App.jsx` | 상태 관리, 화면 연결 |
| `src/components/Sidebar.jsx` | 왼쪽 메뉴와 관심 기업 선택 |
| `src/components/ListPane.jsx` | 관심 기업, 전체 뉴스, 주요 소식, 전체 채팅 |
| `src/components/Watchlist.jsx` | 관심 기업 선택 버튼. 기업은 서버가 준 만큼 나온다 |
| `src/components/BriefingCard.jsx` | 관심 기업 소식 박스 |
| `src/components/NewsCard.jsx` | 소식 박스 |
| `src/components/NewsDetail.jsx` | 밀려 나오는 소식 자세히 보기 |
| `src/components/Chat.jsx` | 대화와 질문창 |
| `src/components/MajorBadge.jsx` | "주요" 표시 |
| `src/components/Toast.jsx` | 새 소식 알림 |
| `src/api/index.js` | VITE_API_URL로 서버와 예시 모드 선택 |
| `src/api/http.js` | 실제 HTTP 요청과 오류 처리 |
| `src/components/BriefingDetail.jsx` | 기업별 근거와 질문 |
| `src/api/mockEvents.js` | 예시 소식 |
| `src/api/mockBriefings.js` | 예시 기업과 관심 기업 소식 |
| `src/lib/` | 새 소식·지난 소식·주요 기준, 시각과 인사, 고른 기업 저장, 시안용 시계 |

## 요청과 응답

[API 명세서](../docs/API명세서.md)에서 응답 구조와 오류를 확인한다.

| 화면 동작 | 서버 요청 |
|---|---|
| 일반 목록과 상세 | `GET /events`, `GET /events/{id}` |
| 1분마다 새 소식 확인 | `GET /events/new?since=...` · 마지막으로 성공한 서버의 checked_at 사용 |
| 기업 선택과 맞춤 카드 | `GET /companies`, `GET /briefings?tickers=CHIP,CARS` |
| 일반 또는 기업 질문 | `POST /ask` · 이어 묻기는 근거가 있는 최근 문답 최대 세 쌍 사용 |
