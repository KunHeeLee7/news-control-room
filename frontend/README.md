# 경제 뉴스 관제실 프론트엔드

React + Vite. 버전은 수업의 `react_basic`과 같다. 지금은 예시 소식 5개로 움직이고, 서버와 AI는 아직 연결하지 않았다.

## 실행

```bash
npm install   # 처음 한 번
npm run dev
```

http://localhost:5173 에 접속한다. 문법 검사는 `npm run lint`, 테스트는 `npm test`, 배포용 빌드는 `npm run build`.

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
| `src/api/index.js` | 서버와 주고받는 곳 (지금은 예시 데이터) |
| `src/api/mockEvents.js` | 예시 소식 |
| `src/api/mockBriefings.js` | 예시 기업과 관심 기업 소식 |
| `src/lib/` | 새 소식·지난 소식·주요 기준, 시각과 인사, 고른 기업 저장, 시안용 시계 |

## FastAPI를 연결할 때

1. `src/api/index.js`의 함수들 안쪽을 `fetch`로 바꾼다. 돌려주는 값의 모양은 그대로 둔다.
   - `getEvents` → `GET /events`
   - `getEvent` → `GET /events/{id}`
   - `getNewEvents` → `GET /events/new?since=`
   - `getCompanies` → `GET /companies`
   - `getBriefings` → `GET /briefings?tickers=`
   - `askQuestion` → `POST /ask`. 이어 묻기를 위해 `App.jsx`에서 같은 대화창의 최근 대화 3번을 `history`로 함께 보낸다
2. `src/lib/demo.js`와 `DemoTimes.jsx`를 지우고, `App.jsx`의 시안용 시계를 `Date.now()`로 바꾼다. 새 소식 확인은 1분마다 되풀이하고, 받은 `checked_at`을 다음 `since`로 쓰며, 아직 안 본 새 소식은 지우지 말고 이어 붙인다.
3. 소식을 나누고 개수를 자르는 일(`src/lib/score.js`)은 서버로 옮긴다.

RNGD API 키는 여기에 넣지 않는다. 브라우저로 보내는 코드는 누구나 볼 수 있으므로 서버의 `.env`에만 둔다.

주고받는 값은 [API 명세서](../docs/API명세서.md)에 있다.
